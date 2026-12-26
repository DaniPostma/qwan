#include "proposal.hpp"

#include "sampling.hpp"

#include <algorithm>
#include <cmath>
#include <queue>
#include <utility>

namespace qwan {
namespace runtime {
namespace spec {

ProposalTree::ProposalTree() {
    ProposalNode root;
    root.node_id = 0;
    root.parent_id = -1;
    root.depth = 0;
    root.token = kInvalidToken;
    root.draft_prob = 1.0;
    root.cumulative_prob = 1.0;
    nodes.push_back(root);
}

bool ProposalTree::valid_node(int32_t id) const {
    return id >= 0 && static_cast<size_t>(id) < nodes.size() &&
           nodes[static_cast<size_t>(id)].node_id == id;
}

uint32_t ProposalTree::max_depth() const {
    uint32_t d = 0;
    for (const ProposalNode& n : nodes) {
        if (n.depth > d) d = n.depth;
    }
    return d;
}

int32_t ProposalTree::find_child(int32_t parent, TokenId token) const {
    if (!valid_node(parent)) return -1;
    for (int32_t child : nodes[static_cast<size_t>(parent)].children) {
        if (valid_node(child) &&
            nodes[static_cast<size_t>(child)].token == token) {
            return child;
        }
    }
    return -1;
}

int32_t ProposalTree::add_node(int32_t parent, TokenId token, double prob) {
    if (!valid_node(parent) || token < 0 || !std::isfinite(prob) ||
        prob < 0.0) {
        return -1;
    }
    const ProposalNode& p = nodes[static_cast<size_t>(parent)];
    ProposalNode n;
    n.node_id = static_cast<int32_t>(nodes.size());
    n.parent_id = parent;
    n.depth = p.depth + 1;
    n.token = token;
    n.draft_prob = prob;
    n.cumulative_prob = p.cumulative_prob * prob;
    nodes.push_back(n);
    nodes[static_cast<size_t>(parent)].children.push_back(n.node_id);
    if (nodes[static_cast<size_t>(parent)].draft_next.empty()) {
        Candidate c;
        c.token = token;
        c.prob = prob;
        c.logprob = prob > 0.0 ? std::log(prob) : 0.0;
        nodes[static_cast<size_t>(parent)].draft_next.push_back(c);
    }
    return n.node_id;
}

bool ProposalTree::set_next_distribution(int32_t node_id,
                                         std::vector<Candidate> dist,
                                         std::string& error) {
    if (!valid_node(node_id)) {
        error = "invalid node id for next distribution";
        return false;
    }
    if (dist.empty()) {
        nodes[static_cast<size_t>(node_id)].draft_next.clear();
        return true;
    }
    if (!sampling::normalize_candidates(dist, error)) return false;
    nodes[static_cast<size_t>(node_id)].draft_next = std::move(dist);
    return true;
}

std::vector<int32_t> ProposalTree::path_to_node(int32_t id) const {
    std::vector<int32_t> path;
    if (!valid_node(id)) return path;
    int32_t cur = id;
    size_t guard = 0;
    while (cur >= 0 && guard <= nodes.size()) {
        path.push_back(cur);
        cur = nodes[static_cast<size_t>(cur)].parent_id;
        ++guard;
    }
    std::reverse(path.begin(), path.end());
    return path;
}

std::vector<TokenId> ProposalTree::path_tokens(int32_t id) const {
    std::vector<TokenId> tokens;
    if (!valid_node(id)) return tokens;
    std::vector<int32_t> path = path_to_node(id);
    for (int32_t node_id : path) {
        if (node_id == 0) continue;
        tokens.push_back(nodes[static_cast<size_t>(node_id)].token);
    }
    return tokens;
}

int32_t ProposalTree::best_leaf() const {
    if (nodes.size() <= 1) return 0;
    int32_t best = -1;
    double best_prob = -1.0;
    for (const ProposalNode& n : nodes) {
        if (n.node_id == 0) continue;
        if (!n.children.empty()) continue;
        if (n.cumulative_prob > best_prob ||
            (n.cumulative_prob == best_prob &&
             (best < 0 || n.node_id < best))) {
            best_prob = n.cumulative_prob;
            best = n.node_id;
        }
    }
    if (best < 0) return 0;
    return best;
}

std::vector<TokenId> ProposalTree::best_path_tokens() const {
    return path_tokens(best_leaf());
}

bool normalize_tree(ProposalTree& tree, std::string& error) {
    error.clear();
    if (tree.nodes.empty()) {
        error = "proposal tree has no root";
        return false;
    }
    if (tree.nodes[0].node_id != 0 || tree.nodes[0].parent_id != -1 ||
        tree.nodes[0].depth != 0 || tree.nodes[0].token != kInvalidToken) {
        error = "proposal tree root is malformed";
        return false;
    }
    tree.nodes[0].draft_prob = 1.0;
    tree.nodes[0].cumulative_prob = 1.0;
    for (size_t i = 0; i < tree.nodes.size(); ++i) {
        ProposalNode& n = tree.nodes[i];
        if (n.node_id != static_cast<int32_t>(i)) {
            error = "proposal node ids are not sequential";
            return false;
        }
        if (!n.draft_next.empty()) {
            if (!sampling::normalize_candidates(n.draft_next, error)) {
                return false;
            }
        }
        for (int32_t child_id : n.children) {
            if (child_id < 0 ||
                static_cast<size_t>(child_id) >= tree.nodes.size()) {
                error = "proposal child id out of range";
                return false;
            }
            ProposalNode& child = tree.nodes[static_cast<size_t>(child_id)];
            if (child.parent_id != n.node_id) {
                error = "proposal child parent mismatch";
                return false;
            }
            if (n.draft_next.empty()) {
                error = "proposal parent has children but no distribution";
                return false;
            }
            double p = sampling::distribution_prob(n.draft_next, child.token);
            if (!(p > 0.0)) {
                error = "proposal child token absent from parent distribution";
                return false;
            }
            child.draft_prob = p;
            child.cumulative_prob = n.cumulative_prob * p;
        }
    }
    return true;
}

bool validate_tree(const ProposalTree& tree, std::string& error) {
    error.clear();
    if (tree.nodes.empty()) {
        error = "proposal tree has no root";
        return false;
    }
    const ProposalNode& root = tree.nodes[0];
    if (root.node_id != 0 || root.parent_id != -1 || root.depth != 0 ||
        root.token != kInvalidToken) {
        error = "proposal tree root is malformed";
        return false;
    }
    for (size_t i = 0; i < tree.nodes.size(); ++i) {
        const ProposalNode& n = tree.nodes[i];
        if (n.node_id != static_cast<int32_t>(i)) {
            error = "proposal node ids are not sequential";
            return false;
        }
        if (i > 0) {
            if (n.parent_id < 0 ||
                static_cast<size_t>(n.parent_id) >= i) {
                error = "proposal node parent is invalid";
                return false;
            }
            const ProposalNode& p =
                tree.nodes[static_cast<size_t>(n.parent_id)];
            if (n.depth != p.depth + 1) {
                error = "proposal node depth mismatch";
                return false;
            }
            if (n.token < 0) {
                error = "proposal node has invalid token";
                return false;
            }
            if (!std::isfinite(n.draft_prob) || n.draft_prob < 0.0 ||
                !std::isfinite(n.cumulative_prob) ||
                n.cumulative_prob < 0.0) {
                error = "proposal node has invalid probability";
                return false;
            }
        }
        if (!n.draft_next.empty()) {
            double sum = 0.0;
            for (const Candidate& c : n.draft_next) {
                if (c.token < 0 || !std::isfinite(c.prob) || c.prob < 0.0) {
                    error = "proposal distribution has invalid candidate";
                    return false;
                }
                sum += c.prob;
            }
            if (!(sum > 0.0) || !std::isfinite(sum)) {
                error = "proposal distribution has zero mass";
                return false;
            }
        }
        for (int32_t child_id : n.children) {
            if (child_id <= n.node_id ||
                static_cast<size_t>(child_id) >= tree.nodes.size()) {
                error = "proposal child id is invalid";
                return false;
            }
            const ProposalNode& child =
                tree.nodes[static_cast<size_t>(child_id)];
            if (child.parent_id != n.node_id) {
                error = "proposal child parent mismatch";
                return false;
            }
            if (n.draft_next.empty() ||
                !(sampling::distribution_prob(n.draft_next, child.token) >
                  0.0)) {
                error = "proposal child token absent from parent distribution";
                return false;
            }
        }
    }
    return true;
}

bool prune_tree(const ProposalTree& tree, const TreeBuildConfig& config,
                ProposalTree& out, std::string& error) {
    error.clear();
    if (!validate_tree(tree, error)) return false;
    ProposalTree result;
    if (!tree.nodes[0].draft_next.empty()) {
        result.nodes[0].draft_next = tree.nodes[0].draft_next;
        if (!sampling::normalize_candidates(result.nodes[0].draft_next,
                                            error)) {
            return false;
        }
    }
    if (config.max_depth == 0 || config.max_nodes == 0 ||
        config.max_branching == 0) {
        out = ProposalTree();
        return true;
    }
    struct Entry {
        int32_t old_id;
        int32_t new_id;
    };
    std::queue<Entry> q;
    q.push(Entry{0, 0});
    uint32_t added = 0;
    while (!q.empty()) {
        Entry e = q.front();
        q.pop();
        const ProposalNode& old_node =
            tree.nodes[static_cast<size_t>(e.old_id)];
        if (old_node.depth >= config.max_depth) continue;
        std::vector<int32_t> children = old_node.children;
        std::sort(children.begin(), children.end(),
                  [&](int32_t a, int32_t b) {
                      const ProposalNode& na =
                          tree.nodes[static_cast<size_t>(a)];
                      const ProposalNode& nb =
                          tree.nodes[static_cast<size_t>(b)];
                      if (na.draft_prob != nb.draft_prob) {
                          return na.draft_prob > nb.draft_prob;
                      }
                      return na.node_id < nb.node_id;
                  });
        uint32_t taken = 0;
        for (int32_t old_child : children) {
            if (taken >= config.max_branching) break;
            if (added >= config.max_nodes) break;
            const ProposalNode& oc =
                tree.nodes[static_cast<size_t>(old_child)];
            if (oc.draft_prob < config.min_probability) continue;
            int32_t new_child =
                result.add_node(e.new_id, oc.token, oc.draft_prob);
            if (new_child < 0) {
                error = "failed to add pruned proposal node";
                return false;
            }
            result.nodes[static_cast<size_t>(new_child)].draft_next =
                oc.draft_next;
            ++added;
            ++taken;
            q.push(Entry{old_child, new_child});
        }
    }
    if (!normalize_tree(result, error)) return false;
    out = std::move(result);
    return true;
}

bool build_chain_tree(const std::vector<std::vector<Candidate>>& distributions,
                      uint32_t max_tokens, ProposalTree& out,
                      std::string& error) {
    error.clear();
    out = ProposalTree();
    uint32_t steps = static_cast<uint32_t>(distributions.size());
    if (max_tokens < steps) steps = max_tokens;
    int32_t current = 0;
    for (uint32_t i = 0; i < steps; ++i) {
        std::vector<Candidate> dist = distributions[i];
        if (dist.empty()) {
            error = "draft step distribution is empty";
            return false;
        }
        if (!sampling::normalize_candidates(dist, error)) return false;
        out.nodes[static_cast<size_t>(current)].draft_next = dist;
        const Candidate& chosen = dist.front();
        int32_t child = out.add_node(current, chosen.token, chosen.prob);
        if (child < 0) {
            error = "failed to add chain proposal node";
            return false;
        }
        current = child;
    }
    return normalize_tree(out, error);
}

bool build_linear_tree(const DraftResponse& response, uint32_t max_tokens,
                       ProposalTree& out, std::string& error) {
    error.clear();
    if (!response.ok) {
        error = response.error.empty() ? "draft response is not ok"
                                       : response.error;
        return false;
    }
    std::vector<std::vector<Candidate>> distributions;
    distributions.reserve(response.steps.size());
    for (const DraftStep& step : response.steps) {
        distributions.push_back(step.candidates);
    }
    return build_chain_tree(distributions, max_tokens, out, error);
}

bool build_proposal_tree(const DraftResponse& response,
                         const TreeBuildConfig& config, ProposalTree& out,
                         std::string& error) {
    error.clear();
    if (!response.ok) {
        error = response.error.empty() ? "draft response is not ok"
                                       : response.error;
        return false;
    }
    if (response.has_tree) {
        ProposalTree source = response.tree;
        if (!validate_tree(source, error)) return false;
        if (!normalize_tree(source, error)) return false;
        return prune_tree(source, config, out, error);
    }
    ProposalTree linear;
    if (!build_linear_tree(response, config.max_depth, linear, error)) {
        return false;
    }
    return prune_tree(linear, config, out, error);
}

}  // namespace spec
}  // namespace runtime
}  // namespace qwan
