// Proposal tree construction, normalization, validation, and pruning.
#pragma once

#include "spec_types.hpp"

#include <string>
#include <vector>

namespace qwan {
namespace runtime {
namespace spec {

bool normalize_tree(ProposalTree& tree, std::string& error);
bool validate_tree(const ProposalTree& tree, std::string& error);
bool prune_tree(const ProposalTree& tree, const TreeBuildConfig& config,
                ProposalTree& out, std::string& error);

bool build_linear_tree(const DraftResponse& response, uint32_t max_tokens,
                       ProposalTree& out, std::string& error);
bool build_proposal_tree(const DraftResponse& response,
                         const TreeBuildConfig& config, ProposalTree& out,
                         std::string& error);

// Convenience constructor for a linear chain with explicit per-step
// distributions. `distributions[i]` is the draft distribution at depth i.
bool build_chain_tree(const std::vector<std::vector<Candidate>>& distributions,
                      uint32_t max_tokens, ProposalTree& out,
                      std::string& error);

}  // namespace spec
}  // namespace runtime
}  // namespace qwan
