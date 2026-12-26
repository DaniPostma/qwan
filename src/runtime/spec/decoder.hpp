// Speculative decoding orchestrator: draft -> tree -> verify -> accept ->
// recover, with adaptive draft length, self-speculation fallback, and training
// hooks.
#pragma once

#include "adaptive.hpp"
#include "draft_model.hpp"
#include "proposal.hpp"
#include "recovery.hpp"
#include "rng.hpp"
#include "sampling.hpp"
#include "spec_types.hpp"
#include "training.hpp"
#include "verification.hpp"

#include <cstdint>
#include <memory>
#include <string>
#include <vector>

namespace qwan {
namespace runtime {
namespace spec {

struct DecodeStepRequest {
    uint64_t request_id = 0;
    int32_t slot = 0;
    std::vector<TokenId> prefix;
    int64_t start_position = 0;
    int64_t max_new_tokens = 1;
    double temperature = 1.0;
    uint32_t top_k = 0;
    double top_p = 1.0;
    bool greedy = false;
    TokenId eos_token = kInvalidToken;
    std::vector<uint8_t> allowed_mask;
    uint64_t rng_seed = 0;
    uint64_t rng_stream = 0;
};

struct DecodeStepResult {
    uint64_t request_id = 0;
    std::vector<TokenId> emitted_tokens;
    uint32_t accepted_draft_tokens = 0;
    uint32_t proposed_draft_tokens = 0;
    bool used_draft_model = false;
    bool used_self_speculation = false;
    bool used_target_only_fallback = false;
    bool hit_eos = false;
    int64_t base_position = 0;
    int64_t new_position = 0;
    RecoveryResult recovery;
    VerificationOutcome verification;
    std::string error;
};

class SpeculativeDecoder {
public:
    SpeculativeDecoder(SpecConfig config, DraftModel* draft,
                       TargetVerifier* target,
                       RngProvider* rng_provider = nullptr);

    void set_config(const SpecConfig& config);
    const SpecConfig& config() const { return config_; }

    void set_draft_model(DraftModel* draft);
    void set_target_verifier(TargetVerifier* target);
    void set_rng_provider(RngProvider* provider);
    void set_self_speculation(SelfSpeculationSource* source,
                              SelfSpeculationConfig config =
                                  SelfSpeculationConfig());
    void set_recovery_port(KvRollbackPort* port);
    void set_training_collector(DraftTrainingCollector* collector);
    void set_training_hook(DraftTrainingHook* hook);
    void add_training_hook(DraftTrainingHook* hook);
    bool remove_training_hook(DraftTrainingHook* hook);
    void set_adaptive_config(const AdaptiveDraftConfig& config);

    bool step(const DecodeStepRequest& request, DecodeStepResult& result,
              std::string& error);
    bool step_batch(const std::vector<DecodeStepRequest>& requests,
                    std::vector<DecodeStepResult>& results,
                    std::string& error);

    AcceptanceStats& stats() { return stats_; }
    const AcceptanceStats& stats() const { return stats_; }
    void reset_stats() { stats_.reset(); }
    AdaptiveDraftLengthController& adaptive() { return adaptive_; }
    const AdaptiveDraftLengthController& adaptive() const {
        return adaptive_;
    }
    DraftTrainingHookSet& training_hooks() { return training_hooks_; }
    const DraftTrainingHookSet& training_hooks() const {
        return training_hooks_;
    }
    void reset();

private:
    bool try_self(const DraftRequest& request, DraftResponse& response,
                  std::string& error);
    void note_external_failure();
    uint32_t choose_draft_length(const DecodeStepRequest& request) const;

    SpecConfig config_;
    DraftModel* draft_;
    TargetVerifier* target_;
    RngProvider* rng_provider_;
    DeterministicRngProvider default_rng_;
    SelfSpeculationSource* self_source_;
    SelfSpeculationConfig self_config_;
    RecoveryManager recovery_;
    AcceptanceSampler sampler_;
    AdaptiveDraftLengthController adaptive_;
    AcceptanceStats stats_;
    DraftTrainingCollector* training_collector_;
    DraftTrainingHookSet training_hooks_;
    uint64_t external_failures_ = 0;
    bool external_disabled_ = false;
};

}  // namespace spec
}  // namespace runtime
}  // namespace qwan
