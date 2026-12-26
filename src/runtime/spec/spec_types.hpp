// QWAN Run 3 A05: speculative decoding shared types.
// C++17, standard library only. No build/runtime dependencies outside this
// directory and the C++ standard library.
#pragma once

#include <cstddef>
#include <cstdint>
#include <string>
#include <vector>

namespace qwan {
namespace runtime {
namespace spec {

using TokenId = int32_t;
constexpr TokenId kInvalidToken = -1;

// How a draft token is tested against the target distribution.
//   Leviathan   : accept draft x with min(1, p(x)/q(x)); on rejection sample
//                 from the positive residual max(0, p-q). (Leviathan et al.)
//   Multinomial : draw independent x~q and y~p; accept when x==y, otherwise
//                 emit y. Distribution is exactly p, with lower acceptance.
//   Greedy      : accept a proposal child equal to argmax(p), else emit
//                 argmax(p). For deterministic temperature=0 decoding.
enum class AcceptanceMode {
    Leviathan = 0,
    Multinomial = 1,
    Greedy = 2,
};

// A token candidate with its (conditional) probability.
struct Candidate {
    TokenId token = kInvalidToken;
    double prob = 0.0;
    double logprob = 0.0;
};

// One draft step: a distribution over next-token candidates. The distribution
// is normalized over `candidates` before use; callers that only have a top-k
// list therefore define q as the renormalized truncated draft distribution.
// That keeps rejection sampling exact with respect to q.
struct DraftStep {
    std::vector<Candidate> candidates;
};

// Request passed to a draft model. `prefix` is optional; hosts with a KV cache
// can pass only start_position and/or a short suffix, while portable draft
// models can consume the full context. `allowed_mask`, when non-empty, has one
// byte per vocabulary entry (0 = disallowed) and is applied to candidates.
struct DraftRequest {
    uint64_t request_id = 0;
    int32_t slot = 0;
    std::vector<TokenId> prefix;
    int64_t start_position = 0;
    uint32_t max_tokens = 4;
    uint32_t max_tree_nodes = 16;
    uint32_t max_branching = 1;
    double temperature = 1.0;
    uint32_t top_k = 0;
    double top_p = 1.0;
    bool greedy = false;
    TokenId eos_token = kInvalidToken;
    std::vector<uint8_t> allowed_mask;
    uint64_t rng_seed = 0;
    uint64_t rng_stream = 0;
};

// A proposal node. Node 0 is always the virtual root (token == kInvalidToken,
// depth 0). `draft_next` holds the conditional draft distribution at the
// context ending at this node; `children` lists the proposal nodes that were
// materialized from that distribution for verification. The distribution may
// contain candidates that were not expanded into children; their mass is
// still needed for exact residual sampling.
struct ProposalNode {
    int32_t node_id = 0;
    int32_t parent_id = -1;
    uint32_t depth = 0;
    TokenId token = kInvalidToken;
    double draft_prob = 1.0;
    double cumulative_prob = 1.0;
    std::vector<Candidate> draft_next;
    std::vector<int32_t> children;
};

struct ProposalTree {
    std::vector<ProposalNode> nodes;

    ProposalTree();

    bool has_draft() const { return nodes.size() > 1; }
    size_t node_count() const { return nodes.size(); }
    size_t draft_node_count() const {
        return nodes.empty() ? 0 : nodes.size() - 1;
    }
    bool valid_node(int32_t id) const;
    uint32_t max_depth() const;
    int32_t find_child(int32_t parent, TokenId token) const;
    int32_t add_node(int32_t parent, TokenId token, double prob);
    bool set_next_distribution(int32_t node_id, std::vector<Candidate> dist,
                               std::string& error);
    std::vector<int32_t> path_to_node(int32_t id) const;
    std::vector<TokenId> path_tokens(int32_t id) const;
    int32_t best_leaf() const;
    std::vector<TokenId> best_path_tokens() const;
};

// Draft response. `tree` is ignored unless `has_tree` is true. Linear drafts
// populate `steps`; tree drafts populate `tree`.
struct DraftResponse {
    bool ok = false;
    std::vector<DraftStep> steps;
    bool has_tree = false;
    ProposalTree tree;
    std::string error;
};

struct TreeBuildConfig {
    uint32_t max_depth = 8;
    uint32_t max_nodes = 64;       // draft nodes, excluding root
    uint32_t max_branching = 2;
    double min_probability = 0.0;
    bool normalize = true;
};

struct SpecConfig {
    uint32_t max_draft_tokens = 4;
    uint32_t min_draft_tokens = 1;
    uint32_t max_tree_nodes = 32;
    uint32_t max_branching = 1;
    double temperature = 1.0;
    uint32_t top_k = 0;
    double top_p = 1.0;
    bool greedy = false;
    AcceptanceMode acceptance = AcceptanceMode::Leviathan;
    bool enable_adaptive = true;
    bool enable_self_speculation = true;
    bool capture_training = false;
    int64_t seed = 0;
};

inline constexpr size_t default_trace_top_k() { return 0; }

}  // namespace spec
}  // namespace runtime
}  // namespace qwan
