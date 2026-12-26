#pragma once

// Self-speculation hooks for early exit.
//
// An early-exit confidence signal can drive a draft proposal that is verified
// by one or more deeper layers. This module owns:
//   * gating (confidence/margin/layer, adaptive draft length),
//   * hook points for integrators to build/inspect drafts and verification,
//   * a deterministic default drafter (single greedy argmax token) when no
//     custom builder hook is installed,
//   * acceptance statistics used by the adaptive draft-length controller.

#include <cstddef>
#include <cstdint>
#include <functional>
#include <utility>
#include <vector>

#include "exit_policy.hpp"
#include "types.hpp"

namespace qwan {
namespace runtime {
namespace earlyexit {

enum class SpeculationMode : int {
    Disabled = 0,
    EarlyExitDraft = 1,  // draft from an early-exit head/layer
    FullDepthDraft = 2,  // draft from a separate full-depth pass
};

struct SelfSpeculationConfig {
    bool enabled = true;
    SpeculationMode mode = SpeculationMode::EarlyExitDraft;
    float min_confidence = 0.70f;
    float min_margin = 0.05f;
    int min_draft_layer = 1;
    int max_draft_tokens = 4;
    bool adaptive_draft_length = true;
    uint32_t min_samples_for_adaptation = 8;

    Status validate() const;
};

struct DraftProposal {
    bool valid = false;
    int slot = -1;
    int draft_layer = -1;
    std::vector<int> token_ids;
    std::vector<float> logits;
    float confidence = 0.0f;
};

struct VerificationResult {
    int slot = -1;
    int proposed = 0;
    int accepted = 0;
    int rejected = 0;
    int bonus = 0;  // extra token accepted after the full draft matched
    std::vector<int> committed_tokens;
};

struct SelfSpeculationStats {
    uint64_t drafts = 0;
    uint64_t verify_passes = 0;
    uint64_t tokens_proposed = 0;
    uint64_t tokens_accepted = 0;
    uint64_t tokens_rejected = 0;
    uint64_t bonus_tokens = 0;

    double acceptance_rate() const;   // accepted / proposed
    double tokens_per_verify_pass() const;  // 1 base + accepted / passes
    double rejection_rate() const;
};

// Optional integrator callbacks. Any callback may be left empty.
struct SelfSpeculationHooks {
    // Return false to veto a speculation opportunity. Called after internal
    // gating passes.
    std::function<bool(int slot, const ExitDecision&)> should_speculate;
    // Custom drafter. Return true and fill `proposal` on success. If empty, the
    // controller uses its single-token greedy default.
    std::function<bool(int slot, const ExitDecision&, const std::vector<float>&,
                       DraftProposal&)>
        build_draft;
    std::function<void(int slot, const DraftProposal&)> on_draft;
    std::function<void(int slot, const VerificationResult&)> on_verification;
    std::function<void(int slot, const ExitDecision&)> on_exit;
};

class SelfSpeculationController {
public:
    SelfSpeculationController() = default;
    explicit SelfSpeculationController(const SelfSpeculationConfig& cfg) {
        initialize(cfg);
    }

    Status initialize(const SelfSpeculationConfig& cfg);
    Status set_config(const SelfSpeculationConfig& cfg);
    const SelfSpeculationConfig& config() const { return config_; }
    bool initialized() const { return initialized_; }

    void set_hooks(SelfSpeculationHooks hooks) { hooks_ = std::move(hooks); }
    const SelfSpeculationHooks& hooks() const { return hooks_; }

    // True if the early-exit decision is eligible for self-speculation.
    bool should_speculate(int slot, const ExitDecision& decision) const;

    // Current draft length (adaptive based on observed acceptance rate).
    int effective_draft_tokens() const;

    // Builds a proposal. Uses hooks.build_draft when installed, otherwise a
    // single greedy argmax token from `logits`. `vocab` must be > 0 for the
    // default drafter. Calls hooks.on_draft before returning true.
    bool build_draft(int slot, const ExitDecision& decision,
                     const float* logits, std::size_t vocab,
                     DraftProposal& out);

    // Convenience overload taking an already constructed proposal.
    bool record_draft(const DraftProposal& proposal);

    // Compares proposal.token_ids with verified_tokens (common prefix), updates
    // stats, and invokes hooks.on_verification. `committed_tokens` contains the
    // accepted draft prefix plus one bonus token when verified_tokens extends
    // beyond the accepted prefix.
    VerificationResult record_verification(int slot,
                                           const DraftProposal& proposal,
                                           const std::vector<int>& verified_tokens);

    void observe_exit(int slot, const ExitDecision& decision);

    const SelfSpeculationStats& stats() const { return stats_; }
    void reset_stats() { stats_ = SelfSpeculationStats{}; }

private:
    bool initialized_ = false;
    SelfSpeculationConfig config_;
    SelfSpeculationHooks hooks_;
    SelfSpeculationStats stats_;
};

}  // namespace earlyexit
}  // namespace runtime
}  // namespace qwan
