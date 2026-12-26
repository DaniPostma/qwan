// Probability utilities and acceptance-sampling helpers.
#pragma once

#include "rng.hpp"
#include "spec_types.hpp"

#include <cstddef>
#include <string>
#include <vector>

namespace qwan {
namespace runtime {
namespace spec {
namespace sampling {

// Sorts candidates by descending probability (ties by token id), merges
// duplicate tokens, rejects negative/non-finite probabilities, and normalizes
// to sum 1. Fills logprob = log(prob).
bool normalize_candidates(std::vector<Candidate>& candidates,
                          std::string& error);

// Converts a dense probability vector into normalized candidates. Optional
// max_count truncates after normalization and renormalizes.
bool candidates_from_probs(const std::vector<double>& probs,
                           std::vector<Candidate>& out,
                           std::string& error,
                           size_t max_count = 0,
                           double min_prob = 0.0);

// Applies temperature, top-k, and nucleus (top-p) filtering to logits and
// returns a dense normalized probability vector. temperature == 0 selects the
// greedy argmax one-hot distribution. -inf logits are allowed.
bool logits_to_probs(const std::vector<double>& logits, double temperature,
                     uint32_t top_k, double top_p, std::vector<double>& probs,
                     std::string& error);

bool candidates_from_logits(const std::vector<double>& logits,
                            double temperature, uint32_t top_k, double top_p,
                            std::vector<Candidate>& out, std::string& error);

double distribution_prob(const std::vector<Candidate>& candidates,
                         TokenId token);

// Positive residual distribution r(v) proportional to max(0, p(v) - q(v)).
// `q` is expected to be normalized over its support. Returns false with an
// empty `out` when the residual has zero mass.
bool residual_distribution(const std::vector<double>& p,
                           const std::vector<Candidate>& q,
                           std::vector<Candidate>& out);

bool sample_categorical(const std::vector<Candidate>& candidates,
                        RandomSource& rng, TokenId& token,
                        double* prob_out = nullptr);

bool sample_probs(const std::vector<double>& probs, RandomSource& rng,
                  TokenId& token, double* prob_out = nullptr);

TokenId argmax_probs(const std::vector<double>& probs);
TokenId argmax_candidates(const std::vector<Candidate>& candidates);

// Expected number of emitted tokens per verification pass for a linear draft
// of length k with i.i.d. per-token acceptance probability alpha, including
// the target bonus token: (1 - alpha^(k+1)) / (1 - alpha).
double expected_tokens_per_pass(double alpha, uint32_t k);

}  // namespace sampling
}  // namespace spec
}  // namespace runtime
}  // namespace qwan
