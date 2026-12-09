#pragma once

#include <string>
#include <string_view>
#include <vector>
#include <unordered_map>
#include <unordered_set>
#include <set>
#include <deque>
#include <algorithm>
#include <functional>
#include <stdexcept>
#include <cstdint>
#include <cmath>
#include <utility>

#include "py_semantics.hpp"


// ---------------------------------------------------------------------------
// Recipe definition (shared by all engine_*.cpp scaffold files)
//
// Two construction shapes exist in the tree and both are supported:
//   * scaffold recipes: RecipeDef{id, name, desc, example, tags, code[, cpp]}
//   * transform recipes: RecipeDef{RecipeInfo{...}, transform_fn[, code]}
//     or default-construct, then set .info and .transform.
// ---------------------------------------------------------------------------

struct RecipeInfo {
    std::string id;
    std::string name;
    std::string description;
    std::string example_prompt;
    std::vector<std::string> tags;
};

// A source transform: (repo-relative path, source, user prompt) ->
// (rewritten source, number of edits). Used by the rewrite recipes.
using RecipeTransformFn = std::function<std::pair<std::string, int>(
    std::string_view, std::string_view, std::string_view)>;

struct RecipeDef {
    std::string id;
    std::string name;
    std::string description;
    std::string example_prompt;
    std::vector<std::string> tags;
    std::string code;           // embedded Python scaffold source
    std::string cpp_code;       // optional: C++ engine implementation source

    RecipeInfo info;                 // transform-recipe metadata (legacy shape)
    RecipeTransformFn transform;     // set when the recipe rewrites source

    RecipeDef() = default;

    // Scaffold shape.
    RecipeDef(std::string id_, std::string name_, std::string desc_, std::string example_,
              std::vector<std::string> tags_, std::string code_, std::string cpp_ = "")
        : id(std::move(id_)), name(std::move(name_)), description(std::move(desc_)),
          example_prompt(std::move(example_)), tags(std::move(tags_)),
          code(std::move(code_)), cpp_code(std::move(cpp_)) {
        info = RecipeInfo{id, name, description, example_prompt, tags};
    }

    // Transform shape.
    RecipeDef(RecipeInfo info_, RecipeTransformFn fn_, std::string code_ = "",
              std::string cpp_ = "")
        : code(std::move(code_)), cpp_code(std::move(cpp_)),
          info(std::move(info_)), transform(std::move(fn_)) {
        id = info.id;
        name = info.name;
        description = info.description;
        example_prompt = info.example_prompt;
        tags = info.tags;
    }
};

inline RecipeDef make_py_scaffold_recipe(
    std::string id,
    std::string name,
    std::string description,
    std::string example_prompt,
    std::vector<std::string> tags,
    std::string code) {
  return RecipeDef{std::move(id), std::move(name), std::move(description),
                   std::move(example_prompt), std::move(tags),
                   std::move(code), ""};
}

// ---------------------------------------------------------------------------
// PINS constraint model (loaded from PINS.json at runtime)
// ---------------------------------------------------------------------------

struct PinConstraint {
    std::string id;             // e.g. "security-01", "typing-02"
    std::string domain;         // e.g. "security", "typing", "performance"
    std::string rule;           // human-readable rule text
    bool hard;                  // hard constraint -> prune if violated
    double weight;              // 0..1, contribution to beam score
};

using PinConstraints = std::vector<PinConstraint>;

// ---------------------------------------------------------------------------
// Working Memory & Entity Graph (flat C++ arrays) — 15_engine_data / 17_engine_knowledge
// ---------------------------------------------------------------------------

struct EntityNode {
    std::string id;             // stable node identifier
    std::string label;          // human-readable label
    std::string type;           // "concept" | "entity" | "constraint" | "goal"
    double importance;          // 0..1, eviction priority
    bool active;                // currently established in session
};

struct EntityEdge {
    std::string source;         // node id
    std::string target;         // node id
    std::string relation;       // "implies" | "requires" | "conflicts" | "type_of" | "part_of"
    double weight;              // 0..1, edge strength
    bool active;
};

class EntityGraph {
  public:
    explicit EntityGraph(size_t max_nodes = 4096)
        : max_nodes_(max_nodes) {}

    size_t add_node(std::string id, std::string label, std::string type,
                    double importance = 0.5) {
        if (node_index_.count(id)) return node_index_[id];
        if (nodes_.size() >= max_nodes_) evict_least_important();
        size_t idx = nodes_.size();
        nodes_.push_back(EntityNode{std::move(id), std::move(label),
                                    std::move(type), importance, true});
        node_index_[nodes_[idx].id] = idx;
        return idx;
    }

    void add_edge(std::string source_id, std::string target_id,
                  std::string relation, double weight = 1.0) {
        auto s_it = node_index_.find(source_id);
        auto t_it = node_index_.find(target_id);
        if (s_it == node_index_.end() || t_it == node_index_.end()) return;
        edges_.push_back(EntityEdge{std::move(source_id), std::move(target_id),
                                    std::move(relation), weight, true});
    }

    const EntityNode* node(std::string_view id) const {
        auto it = node_index_.find(std::string(id));
        if (it == node_index_.end()) return nullptr;
        return &nodes_[it->second];
    }

    std::vector<EntityEdge> outgoing(std::string_view id) const {
        std::vector<EntityEdge> result;
        std::string sid(id);
        for (const auto& e : edges_) {
            if (e.source == sid && e.active) result.push_back(e);
        }
        return result;
    }

    std::vector<EntityEdge> incoming(std::string_view id) const {
        std::vector<EntityEdge> result;
        std::string tid(id);
        for (const auto& e : edges_) {
            if (e.target == tid && e.active) result.push_back(e);
        }
        return result;
    }

    bool has_path(std::string_view start, std::string_view goal,
                  int max_depth = 8) const {
        std::string s(start), g(goal);
        if (s == g) return true;
        std::deque<std::pair<std::string, int>> frontier{{s, 0}};
        std::unordered_set<std::string> visited{s};
        while (!frontier.empty()) {
            auto [node, depth] = frontier.front();
            frontier.pop_front();
            if (depth >= max_depth) continue;
            for (const auto& e : outgoing(node)) {
                if (e.target == g) return true;
                if (visited.insert(e.target).second) {
                    frontier.emplace_back(e.target, depth + 1);
                }
            }
        }
        return false;
    }

    void set_active(std::string_view id, bool active) {
        auto it = node_index_.find(std::string(id));
        if (it != node_index_.end()) nodes_[it->second].active = active;
    }

    size_t size() const { return nodes_.size(); }
    const std::vector<EntityNode>& nodes() const { return nodes_; }
    const std::vector<EntityEdge>& edges() const { return edges_; }

  private:
    void evict_least_important() {
        if (nodes_.empty()) return;
        size_t worst = 0;
        for (size_t i = 1; i < nodes_.size(); ++i) {
            if (nodes_[i].importance < nodes_[worst].importance) worst = i;
        }
        nodes_[worst].active = false;
        node_index_.erase(nodes_[worst].id);
    }

    size_t max_nodes_;
    std::vector<EntityNode> nodes_;       // flat array
    std::vector<EntityEdge> edges_;       // flat array
    std::unordered_map<std::string, size_t> node_index_;
};

// ---------------------------------------------------------------------------
// Goal Decomposition & Sub-Task DAG — 16_engine_intelligence
// ---------------------------------------------------------------------------

struct SubGoal {
    std::string id;
    std::string name;
    std::string description;
    std::vector<std::string> depends_on;  // sub-goal ids this requires
    std::string domain_module;            // e.g. "02", "07", "22", "09"
    bool completed = false;
};

class GoalDAG {
  public:
    void add_goal(SubGoal goal) {
        goals_[goal.id] = std::move(goal);
    }

    // Topological order respecting dependencies; empty on cycle.
    std::vector<std::string> execution_order() const {
        std::vector<std::string> order;
        std::unordered_map<std::string, int> indeg;
        std::unordered_map<std::string, std::vector<std::string>> dependents;

        for (const auto& [id, g] : goals_) {
            indeg[id] = static_cast<int>(g.depends_on.size());
        }
        for (const auto& [id, g] : goals_) {
            for (const auto& dep : g.depends_on) {
                dependents[dep].push_back(id);
            }
        }

        std::deque<std::string> ready;
        for (const auto& [id, d] : indeg) {
            if (d == 0) ready.push_back(id);
        }

        while (!ready.empty()) {
            auto cur = ready.front();
            ready.pop_front();
            order.push_back(cur);
            if (auto dit = dependents.find(cur); dit != dependents.end()) {
                for (const auto& dep : dit->second) {
                    if (--indeg[dep] == 0) ready.push_back(dep);
                }
            }
        }

        if (order.size() != goals_.size()) order.clear();  // cycle detected
        return order;
    }

    bool has_cycle() const { return execution_order().empty() && !goals_.empty(); }

    const SubGoal* goal(std::string_view id) const {
        auto it = goals_.find(std::string(id));
        if (it == goals_.end()) return nullptr;
        return &it->second;
    }

    void mark_completed(std::string_view id) {
        auto it = goals_.find(std::string(id));
        if (it != goals_.end()) it->second.completed = true;
    }

    size_t size() const { return goals_.size(); }

  private:
    std::unordered_map<std::string, SubGoal> goals_;
};

// ---------------------------------------------------------------------------
// Beam Search & Constraint Pruning — 13_engine_algorithms
// ---------------------------------------------------------------------------

struct CandidateChain {
    std::vector<std::string> rule_ids;   // ordered rule / recipe ids
    double score = 0.0;                  // higher is better
    bool valid = true;
    std::vector<std::string> violations; // constraint violations
};

class BeamSearch {
  public:
    BeamSearch(int beam_width = 5, double prune_threshold = 0.0)
        : beam_width_(beam_width), prune_threshold_(prune_threshold) {}

    // Score a candidate chain against PINS constraints.
    double score_chain(const CandidateChain& cand,
                       const PinConstraints& pins) const {
        double score = 1.0;
        for (const auto& pin : pins) {
            bool violated = false;
            for (const auto& rid : cand.rule_ids) {
                // A plan step that *addresses* a domain (goal-security) is not a
                // violation of that domain's pin. Only explicit rule ids count.
                const bool is_goal = rid.rfind("goal-", 0) == 0;
                const bool mentions = rid == pin.id ||
                                      (!is_goal && rid.find(pin.domain) != std::string::npos);
                if (mentions) {
                    if (pin.hard) {
                        violated = true;
                        break;
                    }
                    score *= (1.0 - pin.weight);
                }
            }
            if (violated) return -1.0;  // hard fail
        }
        return score;
    }

    // Run beam search over candidate rule chains, pruning invalid paths.
    std::vector<CandidateChain> search(
        std::vector<CandidateChain> initial,
        const PinConstraints& pins) const {
        std::vector<CandidateChain> beam;
        for (auto& c : initial) {
            c.score = score_chain(c, pins);
            c.valid = c.score >= 0.0;
            if (c.valid && c.score >= prune_threshold_) beam.push_back(c);
        }
        std::sort(beam.begin(), beam.end(),
                  [](const CandidateChain& a, const CandidateChain& b) {
                      return a.score > b.score;
                  });
        if (beam.size() > static_cast<size_t>(beam_width_)) {
            beam.resize(beam_width_);
        }
        return beam;
    }

  private:
    int beam_width_;
    double prune_threshold_;
};

// ---------------------------------------------------------------------------
// Meta-Cognition / Confidence Gate — 14_engine_runtime
// ---------------------------------------------------------------------------

// Engine-internal rule/goal ids are part of the vocabulary even when a caller
// evaluates against a graph that has not explicitly materialized them.
inline const std::unordered_set<std::string>& known_internal_symbols() {
    static const std::unordered_set<std::string> symbols = {
        "goal-plan", "goal-general", "goal-schema", "goal-api",
        "goal-ui", "goal-validation", "goal-tests", "goal-security",
        "goal-scaffold",
        "goal-performance", "goal-docs", "goal-greeting", "goal-social",
        "goal-followup"};
    return symbols;
}

struct InferenceResult {
    double confidence = 0.0;            // 0..1
    bool resolved = false;              // all constraints satisfied
    std::vector<std::string> missing_constraints;
    std::vector<std::string> oov_concepts;  // out-of-vocabulary symbols
    std::vector<std::string> fired_rules;
    std::string explanation;
};

class ConfidenceGate {
  public:
    explicit ConfidenceGate(double emit_threshold = 0.8)
        : emit_threshold_(emit_threshold) {}

    // Evaluate a symbolic inference against established constraints.
    InferenceResult evaluate(const std::vector<std::string>& rule_ids,
                             const PinConstraints& pins,
                             const EntityGraph& graph) const {
        InferenceResult result;
        result.fired_rules = rule_ids;

        double total_weight = 0.0;
        double satisfied_weight = 0.0;

        for (const auto& pin : pins) {
            total_weight += pin.weight;
            bool satisfied = true;
            for (const auto& rid : rule_ids) {
                const bool is_goal = rid.rfind("goal-", 0) == 0;
                const bool mentions = rid == pin.id ||
                                      (!is_goal && rid.find(pin.domain) != std::string::npos);
                if (mentions) {
                    satisfied = false;
                    break;
                }
            }
            if (satisfied) {
                satisfied_weight += pin.weight;
            } else {
                result.missing_constraints.push_back(pin.id);
            }
        }

        result.confidence = total_weight > 0.0
            ? satisfied_weight / total_weight
            : 1.0;
        result.resolved = result.missing_constraints.empty();

        // Detect out-of-vocabulary concepts: rules that reference
        // entities not present in the working-memory graph. Engine-internal
        // rule ids are registered symbols and are never OOV.
        for (const auto& rid : rule_ids) {
            if (graph.node(rid) == nullptr &&
                known_internal_symbols().count(rid) == 0) {
                result.oov_concepts.push_back(rid);
            }
        }

        // Build explanation.
        if (result.resolved && result.oov_concepts.empty()) {
            result.explanation = "All constraints resolved at 100% confidence.";
        } else if (!result.resolved) {
            result.explanation = "Constraint conflict detected: "
                + join(result.missing_constraints, ", ")
                + ". Emission blocked.";
        } else {
            result.explanation = "Out-of-vocabulary concepts: "
                + join(result.oov_concepts, ", ")
                + ". Consider local model translation.";
        }

        return result;
    }

    bool should_emit(const InferenceResult& result) const {
        return result.resolved && result.confidence >= emit_threshold_;
    }

  private:
    double emit_threshold_;

    static std::string join(const std::vector<std::string>& v,
                            const std::string& sep) {
        std::string out;
        for (size_t i = 0; i < v.size(); ++i) {
            if (i > 0) out += sep;
            out += v[i];
        }
        return out;
    }
};

// ---------------------------------------------------------------------------
// Throughput class (informational; engine target 50k–900k tok/s)
// ---------------------------------------------------------------------------

struct ThroughputProfile {
    double tokens_per_second;
    bool full_resolution;   // 100% constraint resolution -> fast path
};

