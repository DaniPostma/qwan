// Training hooks and distillation helpers for draft models.
#pragma once

#include "verification.hpp"

#include <cstddef>
#include <cstdint>
#include <functional>
#include <string>
#include <vector>

namespace qwan {
namespace runtime {
namespace spec {

struct DraftTrainingConfig {
    bool collect_accepted = true;
    bool collect_rejected = true;
    bool collect_bonus = false;
    size_t max_samples = 100000;
    uint32_t target_top_k = 4;
};

struct DraftTrainingSample {
    uint64_t request_id = 0;
    int32_t slot = 0;
    int64_t start_position = 0;
    uint32_t depth = 0;
    int32_t context_node_id = 0;
    TokenId draft_token = kInvalidToken;
    double draft_prob = 0.0;
    TokenId emitted_token = kInvalidToken;
    double target_prob = 0.0;
    bool accepted = false;
    bool replacement = false;
    bool bonus = false;
    std::vector<Candidate> target_top_k;
};

struct DraftTrainingBatch {
    std::vector<DraftTrainingSample> samples;
    uint64_t total_seen = 0;
    uint64_t dropped = 0;
};

class DraftTrainingCollector {
public:
    explicit DraftTrainingCollector(
        DraftTrainingConfig config = DraftTrainingConfig());

    void observe(const VerificationOutcome& outcome,
                 const VerificationItem& item, int64_t start_position);

    bool make_batch(DraftTrainingBatch& batch, size_t max_samples = 0,
                    bool consume = false) const;
    const std::vector<DraftTrainingSample>& samples() const {
        return samples_;
    }
    size_t size() const { return samples_.size(); }
    bool empty() const { return samples_.empty(); }
    void clear();
    uint64_t total_seen() const { return total_seen_; }
    uint64_t dropped() const { return dropped_; }
    const DraftTrainingConfig& config() const { return config_; }

private:
    DraftTrainingConfig config_;
    std::vector<DraftTrainingSample> samples_;
    uint64_t total_seen_ = 0;
    uint64_t dropped_ = 0;
};

struct DistillationLoss {
    double cross_entropy = 0.0;
    double kl = 0.0;
    double entropy = 0.0;
    double top1_agreement = 0.0;
};

bool compute_distillation_loss(const std::vector<double>& draft_probs,
                               const std::vector<double>& target_probs,
                               DistillationLoss& loss, std::string& error);

bool compute_candidate_distillation_loss(
    const std::vector<Candidate>& draft,
    const std::vector<Candidate>& target, size_t vocab_size,
    DistillationLoss& loss, std::string& error);

class DraftTrainingHook {
public:
    virtual ~DraftTrainingHook() = default;
    virtual bool on_batch(const DraftTrainingBatch& batch,
                          std::string& error) = 0;
};

class CallbackDraftTrainingHook : public DraftTrainingHook {
public:
    using Fn = std::function<bool(const DraftTrainingBatch&, std::string&)>;
    explicit CallbackDraftTrainingHook(Fn fn);
    bool on_batch(const DraftTrainingBatch& batch,
                  std::string& error) override;

private:
    Fn fn_;
};

class DraftTrainingHookSet {
public:
    void add_hook(DraftTrainingHook* hook);
    bool remove_hook(DraftTrainingHook* hook);
    void clear();
    size_t size() const { return hooks_.size(); }
    bool dispatch(const DraftTrainingBatch& batch, std::string& error) const;

private:
    std::vector<DraftTrainingHook*> hooks_;
};

}  // namespace spec
}  // namespace runtime
}  // namespace qwan
