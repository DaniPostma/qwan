#include "sampling.hpp"

#include <algorithm>
#include <cmath>
#include <limits>
#include <unordered_map>

namespace qwan {
namespace runtime {
namespace spec {
namespace sampling {

namespace {

bool candidate_less(const Candidate& a, const Candidate& b) {
    if (a.prob != b.prob) return a.prob > b.prob;
    return a.token < b.token;
}

}  // namespace

bool normalize_candidates(std::vector<Candidate>& candidates,
                          std::string& error) {
    error.clear();
    if (candidates.empty()) {
        error = "candidate distribution is empty";
        return false;
    }
    std::sort(candidates.begin(), candidates.end(),
              [](const Candidate& a, const Candidate& b) {
                  return a.token < b.token;
              });
    std::vector<Candidate> merged;
    merged.reserve(candidates.size());
    for (const Candidate& c : candidates) {
        if (c.token < 0) {
            error = "candidate has negative token id";
            return false;
        }
        if (!std::isfinite(c.prob) || c.prob < 0.0) {
            error = "candidate has invalid probability";
            return false;
        }
        if (c.prob == 0.0) continue;
        if (!merged.empty() && merged.back().token == c.token) {
            merged.back().prob += c.prob;
        } else {
            merged.push_back(c);
        }
    }
    if (merged.empty()) {
        error = "candidate distribution has zero total probability";
        return false;
    }
    double sum = 0.0;
    for (const Candidate& c : merged) sum += c.prob;
    if (!std::isfinite(sum) || sum <= 0.0) {
        error = "candidate distribution has invalid total probability";
        return false;
    }
    for (Candidate& c : merged) {
        c.prob /= sum;
        c.logprob = std::log(c.prob);
    }
    std::sort(merged.begin(), merged.end(), candidate_less);
    candidates.swap(merged);
    return true;
}

bool candidates_from_probs(const std::vector<double>& probs,
                           std::vector<Candidate>& out, std::string& error,
                           size_t max_count, double min_prob) {
    error.clear();
    out.clear();
    if (probs.empty()) {
        error = "probability vector is empty";
        return false;
    }
    out.reserve(probs.size());
    for (size_t i = 0; i < probs.size(); ++i) {
        double p = probs[i];
        if (!std::isfinite(p) || p < 0.0) {
            error = "probability vector contains invalid value";
            out.clear();
            return false;
        }
        if (p <= 0.0 || p < min_prob) continue;
        Candidate c;
        c.token = static_cast<TokenId>(i);
        c.prob = p;
        out.push_back(c);
    }
    if (out.empty()) {
        error = "probability vector has no positive entries";
        return false;
    }
    if (!normalize_candidates(out, error)) return false;
    if (max_count > 0 && out.size() > max_count) {
        out.resize(max_count);
        double sum = 0.0;
        for (const Candidate& c : out) sum += c.prob;
        if (!(sum > 0.0)) {
            error = "truncated candidate distribution has zero mass";
            out.clear();
            return false;
        }
        for (Candidate& c : out) {
            c.prob /= sum;
            c.logprob = std::log(c.prob);
        }
    }
    return true;
}

bool logits_to_probs(const std::vector<double>& logits, double temperature,
                     uint32_t top_k, double top_p,
                     std::vector<double>& probs, std::string& error) {
    error.clear();
    probs.clear();
    if (logits.empty()) {
        error = "logits vector is empty";
        return false;
    }
    if (!std::isfinite(temperature) || temperature < 0.0) {
        error = "temperature must be finite and non-negative";
        return false;
    }
    if (!std::isfinite(top_p) || top_p <= 0.0) {
        error = "top_p must be finite and positive";
        return false;
    }
    const size_t n = logits.size();
    for (double v : logits) {
        if (std::isnan(v)) {
            error = "logits contain NaN";
            return false;
        }
    }
    if (temperature == 0.0) {
        size_t best = n;
        double best_v = -std::numeric_limits<double>::infinity();
        for (size_t i = 0; i < n; ++i) {
            if (logits[i] > best_v) {
                best_v = logits[i];
                best = i;
            }
        }
        if (best == n || !std::isfinite(best_v)) {
            error = "logits have no finite argmax";
            return false;
        }
        probs.assign(n, 0.0);
        probs[best] = 1.0;
        return true;
    }

    double max_logit = -std::numeric_limits<double>::infinity();
    for (double v : logits) {
        if (v > max_logit) max_logit = v;
    }
    if (!std::isfinite(max_logit)) {
        error = "logits have no finite entries";
        return false;
    }
    probs.assign(n, 0.0);
    double sum = 0.0;
    for (size_t i = 0; i < n; ++i) {
        if (logits[i] == -std::numeric_limits<double>::infinity()) continue;
        double z = (logits[i] - max_logit) / temperature;
        if (z < -745.0) continue;
        double e = std::exp(z);
        probs[i] = e;
        sum += e;
    }
    if (!(sum > 0.0) || !std::isfinite(sum)) {
        error = "softmax normalization failed";
        probs.clear();
        return false;
    }
    for (double& p : probs) p /= sum;

    if (top_k > 0 && static_cast<size_t>(top_k) < n) {
        std::vector<size_t> idx(n);
        for (size_t i = 0; i < n; ++i) idx[i] = i;
        std::sort(idx.begin(), idx.end(), [&](size_t a, size_t b) {
            if (probs[a] != probs[b]) return probs[a] > probs[b];
            return a < b;
        });
        std::vector<double> filtered(n, 0.0);
        for (size_t i = 0; i < static_cast<size_t>(top_k); ++i) {
            filtered[idx[i]] = probs[idx[i]];
        }
        probs.swap(filtered);
    }

    if (top_p < 1.0) {
        std::vector<size_t> idx;
        idx.reserve(n);
        for (size_t i = 0; i < n; ++i) {
            if (probs[i] > 0.0) idx.push_back(i);
        }
        std::sort(idx.begin(), idx.end(), [&](size_t a, size_t b) {
            if (probs[a] != probs[b]) return probs[a] > probs[b];
            return a < b;
        });
        double cumulative = 0.0;
        std::vector<double> filtered(n, 0.0);
        for (size_t i : idx) {
            filtered[i] = probs[i];
            cumulative += probs[i];
            if (cumulative >= top_p) break;
        }
        probs.swap(filtered);
    }

    double renorm = 0.0;
    for (double p : probs) renorm += p;
    if (!(renorm > 0.0) || !std::isfinite(renorm)) {
        error = "filtered distribution has zero mass";
        probs.clear();
        return false;
    }
    for (double& p : probs) p /= renorm;
    return true;
}

bool candidates_from_logits(const std::vector<double>& logits,
                            double temperature, uint32_t top_k, double top_p,
                            std::vector<Candidate>& out, std::string& error) {
    std::vector<double> probs;
    if (!logits_to_probs(logits, temperature, top_k, top_p, probs, error)) {
        return false;
    }
    return candidates_from_probs(probs, out, error);
}

double distribution_prob(const std::vector<Candidate>& candidates,
                         TokenId token) {
    for (const Candidate& c : candidates) {
        if (c.token == token) return c.prob;
    }
    return 0.0;
}

bool residual_distribution(const std::vector<double>& p,
                           const std::vector<Candidate>& q,
                           std::vector<Candidate>& out) {
    out.clear();
    if (p.empty()) return false;
    std::vector<double> qmap(p.size(), 0.0);
    for (const Candidate& c : q) {
        if (c.token < 0) continue;
        size_t idx = static_cast<size_t>(c.token);
        if (idx < qmap.size() && std::isfinite(c.prob) && c.prob > 0.0) {
            qmap[idx] += c.prob;
        }
    }
    double sum = 0.0;
    out.reserve(p.size());
    for (size_t i = 0; i < p.size(); ++i) {
        double pi = p[i];
        if (!std::isfinite(pi) || pi <= 0.0) continue;
        double r = pi - qmap[i];
        if (r <= 0.0) continue;
        Candidate c;
        c.token = static_cast<TokenId>(i);
        c.prob = r;
        out.push_back(c);
        sum += r;
    }
    if (!(sum > 0.0) || !std::isfinite(sum)) {
        out.clear();
        return false;
    }
    for (Candidate& c : out) {
        c.prob /= sum;
        c.logprob = std::log(c.prob);
    }
    std::sort(out.begin(), out.end(), candidate_less);
    return true;
}

bool sample_categorical(const std::vector<Candidate>& candidates,
                        RandomSource& rng, TokenId& token, double* prob_out) {
    token = kInvalidToken;
    if (prob_out) *prob_out = 0.0;
    if (candidates.empty()) return false;
    double total = 0.0;
    for (const Candidate& c : candidates) {
        if (c.token < 0 || !std::isfinite(c.prob) || c.prob < 0.0) return false;
        total += c.prob;
    }
    if (!(total > 0.0) || !std::isfinite(total)) return false;
    double u = rng.uniform01() * total;
    double cumulative = 0.0;
    TokenId last = kInvalidToken;
    double last_prob = 0.0;
    for (const Candidate& c : candidates) {
        if (c.prob <= 0.0) continue;
        last = c.token;
        last_prob = c.prob / total;
        cumulative += c.prob;
        if (u < cumulative) {
            token = c.token;
            if (prob_out) *prob_out = c.prob / total;
            return true;
        }
    }
    if (last == kInvalidToken) return false;
    token = last;
    if (prob_out) *prob_out = last_prob;
    return true;
}

bool sample_probs(const std::vector<double>& probs, RandomSource& rng,
                  TokenId& token, double* prob_out) {
    token = kInvalidToken;
    if (prob_out) *prob_out = 0.0;
    if (probs.empty()) return false;
    double total = 0.0;
    for (double p : probs) {
        if (!std::isfinite(p) || p < 0.0) return false;
        total += p;
    }
    if (!(total > 0.0) || !std::isfinite(total)) return false;
    double u = rng.uniform01() * total;
    double cumulative = 0.0;
    TokenId last = kInvalidToken;
    double last_prob = 0.0;
    for (size_t i = 0; i < probs.size(); ++i) {
        double p = probs[i];
        if (p <= 0.0) continue;
        last = static_cast<TokenId>(i);
        last_prob = p / total;
        cumulative += p;
        if (u < cumulative) {
            token = last;
            if (prob_out) *prob_out = last_prob;
            return true;
        }
    }
    if (last == kInvalidToken) return false;
    token = last;
    if (prob_out) *prob_out = last_prob;
    return true;
}

TokenId argmax_probs(const std::vector<double>& probs) {
    TokenId best = kInvalidToken;
    double best_v = -std::numeric_limits<double>::infinity();
    for (size_t i = 0; i < probs.size(); ++i) {
        if (std::isfinite(probs[i]) && probs[i] > best_v) {
            best_v = probs[i];
            best = static_cast<TokenId>(i);
        }
    }
    return best;
}

TokenId argmax_candidates(const std::vector<Candidate>& candidates) {
    TokenId best = kInvalidToken;
    double best_v = -std::numeric_limits<double>::infinity();
    for (const Candidate& c : candidates) {
        if (std::isfinite(c.prob) && c.prob > best_v) {
            best_v = c.prob;
            best = c.token;
        }
    }
    return best;
}

double expected_tokens_per_pass(double alpha, uint32_t k) {
    if (!std::isfinite(alpha)) return 1.0;
    if (alpha < 0.0) alpha = 0.0;
    if (alpha > 1.0) alpha = 1.0;
    if (alpha == 1.0) return static_cast<double>(k) + 1.0;
    double pow = 1.0;
    for (uint32_t i = 0; i < k + 1; ++i) pow *= alpha;
    return (1.0 - pow) / (1.0 - alpha);
}

}  // namespace sampling
}  // namespace spec
}  // namespace runtime
}  // namespace qwan
