#include "verification.hpp"

#include "sampling.hpp"

#include <algorithm>
#include <cmath>
#include <limits>
#include <unordered_map>
#include <utility>

namespace qwan {
namespace runtime {
namespace spec {

CallbackTargetVerifier::CallbackTargetVerifier(int64_t vocab_size,
                                               VerifyFn fn)
    : vocab_size_(vocab_size), fn_(std::move(fn)) {}

bool CallbackTargetVerifier::verify_batch(
    const VerificationBatchRequest& request,
    VerificationBatchResponse& response, std::string& error) {
    error.clear();
    response = VerificationBatchResponse();
    if (!fn_) {
        error = "callback target verifier has no verify function";
        return false;
    }
    if (!fn_(request, response, error)) {
        if (error.empty()) error = "callback target verifier failed";
        return false;
    }
    return true;
}

namespace {

bool apply_allowed_mask(std::vector<double>& probs,
                        const std::vector<uint8_t>& mask,
                        std::string& error) {
    if (mask.empty()) return true;
    if (mask.size() != probs.size()) {
        error = "allowed_mask size does not match vocabulary size";
        return false;
    }
    double sum = 0.0;
    for (size_t i = 0; i < probs.size(); ++i) {
        if (!mask[i]) probs[i] = 0.0;
        if (probs[i] < 0.0 || !std::isfinite(probs[i])) {
            error = "target distribution contains invalid probability";
            return false;
        }
        sum += probs[i];
    }
    if (!(sum > 0.0) || !std::isfinite(sum)) {
        error = "allowed_mask leaves no target probability mass";
        return false;
    }
    for (double& p : probs) p /= sum;
    return true;
}

bool normalize_dense_probs(std::vector<double>& probs, std::string& error) {
    if (probs.empty()) {
        error = "target probability vector is empty";
        return false;
    }
    double sum = 0.0;
    for (double p : probs) {
        if (!std::isfinite(p) || p < 0.0) {
            error = "target probability vector has invalid entry";
            return false;
        }
        sum += p;
    }
    if (!(sum > 0.0) || !std::isfinite(sum)) {
        error = "target probability vector has zero mass";
        return false;
    }
    for (double& p : probs) p /= sum;
    return true;
}

}  // namespace

bool AcceptanceSampler::sample(const VerificationParams& params,
                               const ProposalTree& tree,
                               const VerificationItemOutput& target,
                               RandomSource& rng, VerificationOutcome& outcome,
                               std::string& error) const {
    error.clear();
    outcome = VerificationOutcome();
    outcome.request_id = target.request_id;
    if (!validate_tree(tree, error)) return false;
    uint32_t proposed_depth = 0;
    for (const ProposalNode& n : tree.nodes) {
        if (!n.draft_next.empty() && n.depth + 1 > proposed_depth) {
            proposed_depth = n.depth + 1;
        }
    }
    outcome.proposed_draft_tokens = proposed_depth;
    outcome.proposed_tree_nodes =
        static_cast<uint32_t>(tree.draft_node_count());
    outcome.draft_path_tokens = tree.best_path_tokens();
    outcome.direct_fallback =
        !tree.has_draft() && tree.nodes[0].draft_next.empty();

    std::unordered_map<int32_t, std::vector<double>> prob_cache;
    auto get_probs = [&](int32_t node_id,
                         const std::vector<double>*& out) -> bool {
        auto it = prob_cache.find(node_id);
        if (it != prob_cache.end()) {
            out = &it->second;
            return true;
        }
        const TargetNodeOutput* found = nullptr;
        for (const TargetNodeOutput& n : target.nodes) {
            if (n.context_node_id == node_id) {
                found = &n;
                break;
            }
        }
        if (!found) {
            error = "target verifier omitted context node " +
                    std::to_string(node_id);
            return false;
        }
        std::vector<double> probs;
        if (found->has_probs && !found->probs.empty()) {
            probs = found->probs;
            if (!normalize_dense_probs(probs, error)) return false;
        } else if (!found->logits.empty()) {
            if (!sampling::logits_to_probs(found->logits, params.temperature,
                                           params.top_k, params.top_p, probs,
                                           error)) {
                return false;
            }
        } else if (!found->probs.empty()) {
            probs = found->probs;
            if (!normalize_dense_probs(probs, error)) return false;
        } else {
            error = "target node " + std::to_string(node_id) +
                    " has neither logits nor probabilities";
            return false;
        }
        if (target.vocab_size > 0 &&
            static_cast<int64_t>(probs.size()) != target.vocab_size) {
            error = "target node vocabulary size mismatch";
            return false;
        }
        if (!apply_allowed_mask(probs, params.allowed_mask, error)) {
            return false;
        }
        auto inserted =
            prob_cache.emplace(node_id, std::move(probs));
        out = &inserted.first->second;
        return true;
    };

    const int64_t max_new =
        params.max_new_tokens < 0
            ? std::numeric_limits<int64_t>::max()
            : params.max_new_tokens;
    if (max_new <= 0) return true;

    const AcceptanceMode mode =
        params.greedy ? AcceptanceMode::Greedy : params.mode;

    auto fill_trace_top = [&](VerificationStepTrace& tr,
                              const std::vector<double>& p) {
        if (params.trace_top_k == 0) return;
        std::string ignored;
        std::vector<Candidate> top;
        if (sampling::candidates_from_probs(p, top, ignored,
                                            params.trace_top_k)) {
            tr.target_top_k = std::move(top);
        }
    };

    auto is_eos = [&](TokenId token) {
        return params.eos_token >= 0 && token == params.eos_token;
    };

    int32_t current = 0;
    while (static_cast<int64_t>(outcome.emitted.size()) < max_new) {
        if (!tree.valid_node(current)) {
            error = "proposal tree traversal reached invalid node";
            return false;
        }
        const ProposalNode& node =
            tree.nodes[static_cast<size_t>(current)];
        const std::vector<double>* p_ptr = nullptr;
        if (!get_probs(current, p_ptr)) return false;
        const std::vector<double>& p = *p_ptr;

        std::vector<Candidate> q;
        if (!node.draft_next.empty()) {
            q = node.draft_next;
            if (!sampling::normalize_candidates(q, error)) return false;
        }

        if (q.empty()) {
            TokenId token = kInvalidToken;
            double prob = 0.0;
            if (mode == AcceptanceMode::Greedy) {
                token = sampling::argmax_probs(p);
                if (token < 0) {
                    error = "target distribution has no argmax";
                    return false;
                }
                prob = p[static_cast<size_t>(token)];
            } else if (!sampling::sample_probs(p, rng, token, &prob)) {
                error = "failed to sample bonus token from target";
                return false;
            }
            AcceptedToken at;
            at.token = token;
            at.target_prob = prob;
            at.from_draft = false;
            at.depth = node.depth + 1;
            at.bonus = true;
            outcome.emitted.push_back(at);
            ++outcome.bonus_tokens;
            VerificationStepTrace tr;
            tr.depth = at.depth;
            tr.context_node_id = current;
            tr.target_token = token;
            tr.target_prob = prob;
            tr.emitted_token = token;
            tr.bonus = true;
            fill_trace_top(tr, p);
            outcome.trace.push_back(std::move(tr));
            break;
        }

        if (mode == AcceptanceMode::Greedy) {
            TokenId targ = sampling::argmax_probs(p);
            if (targ < 0) {
                error = "target distribution has no argmax";
                return false;
            }
            int32_t child = tree.find_child(current, targ);
            if (child >= 0) {
                double qprob = sampling::distribution_prob(q, targ);
                AcceptedToken at;
                at.token = targ;
                at.target_prob = p[static_cast<size_t>(targ)];
                at.draft_prob = qprob;
                at.from_draft = true;
                at.depth = tree.nodes[static_cast<size_t>(child)].depth;
                outcome.emitted.push_back(at);
                ++outcome.accepted_draft_tokens;
                VerificationStepTrace tr;
                tr.depth = at.depth;
                tr.context_node_id = current;
                tr.draft_token = targ;
                tr.draft_prob = qprob;
                tr.target_token = targ;
                tr.target_prob = at.target_prob;
                tr.emitted_token = targ;
                tr.accepted = true;
                fill_trace_top(tr, p);
                outcome.trace.push_back(std::move(tr));
                if (is_eos(targ)) break;
                current = child;
                continue;
            }
            AcceptedToken at;
            at.token = targ;
            at.target_prob = p[static_cast<size_t>(targ)];
            at.from_draft = false;
            at.depth = node.depth + 1;
            outcome.emitted.push_back(at);
            outcome.had_rejection = true;
            outcome.replacement_token = targ;
            VerificationStepTrace tr;
            tr.depth = at.depth;
            tr.context_node_id = current;
            tr.target_token = targ;
            tr.target_prob = at.target_prob;
            tr.emitted_token = targ;
            tr.replacement = true;
            fill_trace_top(tr, p);
            outcome.trace.push_back(std::move(tr));
            break;
        }

        TokenId x = kInvalidToken;
        double qx = 0.0;
        if (!sampling::sample_categorical(q, rng, x, &qx)) {
            error = "failed to sample draft candidate";
            return false;
        }

        if (mode == AcceptanceMode::Multinomial) {
            TokenId y = kInvalidToken;
            double py = 0.0;
            if (!sampling::sample_probs(p, rng, y, &py)) {
                error = "failed to sample target candidate";
                return false;
            }
            if (x == y) {
                int32_t child = tree.find_child(current, x);
                AcceptedToken at;
                at.token = x;
                at.target_prob = py;
                at.draft_prob = qx;
                at.from_draft = true;
                at.depth = child >= 0
                               ? tree.nodes[static_cast<size_t>(child)].depth
                               : node.depth + 1;
                outcome.emitted.push_back(at);
                ++outcome.accepted_draft_tokens;
                VerificationStepTrace tr;
                tr.depth = at.depth;
                tr.context_node_id = current;
                tr.draft_token = x;
                tr.draft_prob = qx;
                tr.target_token = y;
                tr.target_prob = py;
                tr.emitted_token = x;
                tr.accepted = true;
                fill_trace_top(tr, p);
                outcome.trace.push_back(std::move(tr));
                if (is_eos(x)) break;
                if (child >= 0) {
                    current = child;
                    continue;
                }
                break;
            }
            AcceptedToken at;
            at.token = y;
            at.target_prob = py;
            at.from_draft = false;
            at.depth = node.depth + 1;
            outcome.emitted.push_back(at);
            outcome.had_rejection = true;
            outcome.replacement_token = y;
            outcome.rejected_node_id = tree.find_child(current, x);
            VerificationStepTrace tr;
            tr.depth = at.depth;
            tr.context_node_id = current;
            tr.draft_token = x;
            tr.draft_prob = qx;
            tr.target_token = y;
            tr.target_prob = py;
            tr.emitted_token = y;
            tr.replacement = true;
            fill_trace_top(tr, p);
            outcome.trace.push_back(std::move(tr));
            break;
        }

        // Leviathan rejection sampling.
        double px = 0.0;
        if (x >= 0 && static_cast<size_t>(x) < p.size()) {
            px = p[static_cast<size_t>(x)];
        }
        double accept_prob = qx > 0.0 ? std::min(1.0, px / qx) : 0.0;
        double u = rng.uniform01();
        if (u < accept_prob) {
            int32_t child = tree.find_child(current, x);
            AcceptedToken at;
            at.token = x;
            at.target_prob = px;
            at.draft_prob = qx;
            at.from_draft = true;
            at.depth = child >= 0
                           ? tree.nodes[static_cast<size_t>(child)].depth
                           : node.depth + 1;
            outcome.emitted.push_back(at);
            ++outcome.accepted_draft_tokens;
            VerificationStepTrace tr;
            tr.depth = at.depth;
            tr.context_node_id = current;
            tr.draft_token = x;
            tr.draft_prob = qx;
            tr.target_token = x;
            tr.target_prob = px;
            tr.emitted_token = x;
            tr.accepted = true;
            fill_trace_top(tr, p);
            outcome.trace.push_back(std::move(tr));
            if (is_eos(x)) break;
            if (child >= 0) {
                current = child;
                continue;
            }
            break;
        }

        std::vector<Candidate> residual;
        TokenId y = kInvalidToken;
        double py = 0.0;
        bool sampled = false;
        if (sampling::residual_distribution(p, q, residual)) {
            sampled = sampling::sample_categorical(residual, rng, y, &py);
        }
        if (!sampled) {
            if (!sampling::sample_probs(p, rng, y, &py)) {
                error = "failed to sample rejection recovery token";
                return false;
            }
        }
        AcceptedToken at;
        at.token = y;
        at.target_prob = py;
        at.from_draft = false;
        at.depth = node.depth + 1;
        outcome.emitted.push_back(at);
        outcome.had_rejection = true;
        outcome.replacement_token = y;
        outcome.rejected_node_id = tree.find_child(current, x);
        VerificationStepTrace tr;
        tr.depth = at.depth;
        tr.context_node_id = current;
        tr.draft_token = x;
        tr.draft_prob = qx;
        tr.target_token = y;
        tr.target_prob = py;
        tr.emitted_token = y;
        tr.replacement = true;
        fill_trace_top(tr, p);
        outcome.trace.push_back(std::move(tr));
        break;
    }

    return true;
}

void AcceptanceStats::record(const VerificationOutcome& outcome) {
    ++passes;
    draft_tokens_proposed += outcome.proposed_draft_tokens;
    draft_tokens_accepted += outcome.accepted_draft_tokens;
    emitted_tokens += outcome.emitted.size();
    if (outcome.had_rejection) ++rejected_passes;
    bonus_tokens += outcome.bonus_tokens;
    if (outcome.direct_fallback) ++direct_fallbacks;
    if (!outcome.error.empty()) ++verification_errors;
    for (const VerificationStepTrace& tr : outcome.trace) {
        if (tr.replacement) ++replacement_tokens;
    }
    size_t need = std::max<size_t>(
        outcome.proposed_draft_tokens, outcome.accepted_draft_tokens) +
        1;
    if (proposed_histogram.size() < need) proposed_histogram.resize(need, 0);
    if (accepted_histogram.size() < need) accepted_histogram.resize(need, 0);
    ++proposed_histogram[outcome.proposed_draft_tokens];
    ++accepted_histogram[outcome.accepted_draft_tokens];
}

void AcceptanceStats::merge(const AcceptanceStats& other) {
    passes += other.passes;
    draft_tokens_proposed += other.draft_tokens_proposed;
    draft_tokens_accepted += other.draft_tokens_accepted;
    emitted_tokens += other.emitted_tokens;
    rejected_passes += other.rejected_passes;
    bonus_tokens += other.bonus_tokens;
    replacement_tokens += other.replacement_tokens;
    direct_fallbacks += other.direct_fallbacks;
    verification_errors += other.verification_errors;
    if (proposed_histogram.size() < other.proposed_histogram.size()) {
        proposed_histogram.resize(other.proposed_histogram.size(), 0);
    }
    for (size_t i = 0; i < other.proposed_histogram.size(); ++i) {
        proposed_histogram[i] += other.proposed_histogram[i];
    }
    if (accepted_histogram.size() < other.accepted_histogram.size()) {
        accepted_histogram.resize(other.accepted_histogram.size(), 0);
    }
    for (size_t i = 0; i < other.accepted_histogram.size(); ++i) {
        accepted_histogram[i] += other.accepted_histogram[i];
    }
}

void AcceptanceStats::reset() {
    passes = 0;
    draft_tokens_proposed = 0;
    draft_tokens_accepted = 0;
    emitted_tokens = 0;
    rejected_passes = 0;
    bonus_tokens = 0;
    replacement_tokens = 0;
    direct_fallbacks = 0;
    verification_errors = 0;
    proposed_histogram.clear();
    accepted_histogram.clear();
}

double AcceptanceStats::acceptance_rate() const {
    if (draft_tokens_proposed == 0) return 0.0;
    return static_cast<double>(draft_tokens_accepted) /
           static_cast<double>(draft_tokens_proposed);
}

double AcceptanceStats::mean_accepted_drafts() const {
    if (passes == 0) return 0.0;
    return static_cast<double>(draft_tokens_accepted) /
           static_cast<double>(passes);
}

double AcceptanceStats::tokens_per_pass() const {
    if (passes == 0) return 0.0;
    return static_cast<double>(emitted_tokens) /
           static_cast<double>(passes);
}

double AcceptanceStats::rejection_rate() const {
    if (passes == 0) return 0.0;
    return static_cast<double>(rejected_passes) /
           static_cast<double>(passes);
}

}  // namespace spec
}  // namespace runtime
}  // namespace qwan
