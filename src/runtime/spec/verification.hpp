// Target verification batch API and acceptance sampling.
#pragma once

#include "proposal.hpp"
#include "rng.hpp"
#include "spec_types.hpp"

#include <cstdint>
#include <functional>
#include <string>
#include <vector>

namespace qwan {
namespace runtime {
namespace spec {

// Target output for one context node. Node 0 is the root context (prefix).
// Node id > 0 is the context ending with that proposal node's token. The
// verifier may return raw logits (temperature/top-k/top-p are applied by the
// sampler) or final normalized probabilities via has_probs=true.
struct TargetNodeOutput {
    int32_t context_node_id = 0;
    std::vector<double> logits;
    std::vector<double> probs;
    bool has_probs = false;
};

struct VerificationItemOutput {
    uint64_t request_id = 0;
    int64_t vocab_size = 0;
    std::vector<TargetNodeOutput> nodes;
};

struct VerificationItem {
    uint64_t request_id = 0;
    int32_t slot = 0;
    std::vector<TokenId> prefix;
    int64_t start_position = 0;
    ProposalTree tree;
    double temperature = 1.0;
    uint32_t top_k = 0;
    double top_p = 1.0;
    bool greedy = false;
    AcceptanceMode acceptance = AcceptanceMode::Leviathan;
    int64_t max_new_tokens = -1;
    TokenId eos_token = kInvalidToken;
    std::vector<uint8_t> allowed_mask;
};

struct VerificationBatchRequest {
    std::vector<VerificationItem> items;
};

struct VerificationBatchResponse {
    std::vector<VerificationItemOutput> items;
};

// Target model verification protocol. A runtime adapter runs the target model
// once over the union of prefix + tree nodes (tree attention mask), returning
// a next-token distribution for the root and for every materialized node.
class TargetVerifier {
public:
    virtual ~TargetVerifier() = default;
    virtual int64_t vocab_size() const = 0;
    virtual bool verify_batch(const VerificationBatchRequest& request,
                              VerificationBatchResponse& response,
                              std::string& error) = 0;
};

class CallbackTargetVerifier : public TargetVerifier {
public:
    using VerifyFn = std::function<bool(const VerificationBatchRequest&,
                                        VerificationBatchResponse&,
                                        std::string&)>;

    CallbackTargetVerifier(int64_t vocab_size, VerifyFn fn);

    int64_t vocab_size() const override { return vocab_size_; }
    bool verify_batch(const VerificationBatchRequest& request,
                      VerificationBatchResponse& response,
                      std::string& error) override;

private:
    int64_t vocab_size_;
    VerifyFn fn_;
};

struct VerificationParams {
    AcceptanceMode mode = AcceptanceMode::Leviathan;
    double temperature = 1.0;
    uint32_t top_k = 0;
    double top_p = 1.0;
    bool greedy = false;
    int64_t max_new_tokens = -1;  // < 0 means unlimited
    TokenId eos_token = kInvalidToken;
    size_t trace_top_k = 0;
    std::vector<uint8_t> allowed_mask;
};

struct AcceptedToken {
    TokenId token = kInvalidToken;
    double target_prob = 0.0;
    double draft_prob = 0.0;
    bool from_draft = false;
    uint32_t depth = 0;
    bool bonus = false;
};

struct VerificationStepTrace {
    uint32_t depth = 0;
    int32_t context_node_id = 0;
    TokenId draft_token = kInvalidToken;
    double draft_prob = 0.0;
    TokenId target_token = kInvalidToken;
    double target_prob = 0.0;
    TokenId emitted_token = kInvalidToken;
    bool accepted = false;
    bool replacement = false;
    bool bonus = false;
    std::vector<Candidate> target_top_k;
};

struct VerificationOutcome {
    uint64_t request_id = 0;
    std::vector<AcceptedToken> emitted;
    uint32_t accepted_draft_tokens = 0;
    uint32_t proposed_draft_tokens = 0;
    uint32_t proposed_tree_nodes = 0;
    uint32_t bonus_tokens = 0;
    bool had_rejection = false;
    int32_t rejected_node_id = -1;
    TokenId replacement_token = kInvalidToken;
    bool direct_fallback = false;
    std::vector<TokenId> draft_path_tokens;
    std::vector<VerificationStepTrace> trace;
    std::string error;
};

class AcceptanceSampler {
public:
    bool sample(const VerificationParams& params, const ProposalTree& tree,
                const VerificationItemOutput& target, RandomSource& rng,
                VerificationOutcome& outcome, std::string& error) const;
};

struct AcceptanceStats {
    uint64_t passes = 0;
    uint64_t draft_tokens_proposed = 0;
    uint64_t draft_tokens_accepted = 0;
    uint64_t emitted_tokens = 0;
    uint64_t rejected_passes = 0;
    uint64_t bonus_tokens = 0;
    uint64_t replacement_tokens = 0;
    uint64_t direct_fallbacks = 0;
    uint64_t verification_errors = 0;
    std::vector<uint64_t> proposed_histogram;
    std::vector<uint64_t> accepted_histogram;

    void record(const VerificationOutcome& outcome);
    void merge(const AcceptanceStats& other);
    void reset();

    double acceptance_rate() const;
    double mean_accepted_drafts() const;
    double tokens_per_pass() const;
    double rejection_rate() const;
};

}  // namespace spec
}  // namespace runtime
}  // namespace qwan
