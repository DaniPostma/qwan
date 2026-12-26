#include "metrics.hpp"

#include "fast_model.hpp"

#include "../self_supervised.hpp"

#include <algorithm>
#include <cmath>
#include <cstddef>
#include <exception>
#include <numeric>

namespace qwan::train::onepass {

namespace {

bool finite_d(double v) { return std::isfinite(v) != 0; }

bool better_score(double score, int32_t id, double other_score, int32_t other_id) {
    if (score != other_score) return score > other_score;
    return id < other_id;
}

}  // namespace

PlateauDetector::PlateauDetector(const EarlyStopConfig& config) : cfg_(config) {}

bool PlateauDetector::update(double loss) {
    history_.push_back(loss);
    if (!cfg_.enabled) {
        return false;
    }
    if (!has_best_ || loss < best_loss_ - cfg_.min_delta) {
        has_best_ = true;
        best_loss_ = loss;
        wait_ = 0;
        return false;
    }
    ++wait_;
    return cfg_.patience > 0 && wait_ >= cfg_.patience;
}

void PlateauDetector::reset() {
    has_best_ = false;
    best_loss_ = 0.0;
    wait_ = 0;
    history_.clear();
}

bool validate_quality_weights(const QualityWeights& weights, std::string* error) {
    auto fail = [&](const char* msg) {
        if (error) *error = msg;
        return false;
    };
    if (!finite_d(weights.keyword_retention) || weights.keyword_retention < 0.0) {
        return fail("onepass: quality keyword_retention weight must be finite and >= 0");
    }
    if (!finite_d(weights.accuracy) || weights.accuracy < 0.0) {
        return fail("onepass: quality accuracy weight must be finite and >= 0");
    }
    if (!finite_d(weights.perplexity) || weights.perplexity < 0.0) {
        return fail("onepass: quality perplexity weight must be finite and >= 0");
    }
    if (weights.keyword_retention + weights.accuracy + weights.perplexity <= 0.0) {
        return fail("onepass: quality weights must have a positive sum");
    }
    if (error) error->clear();
    return true;
}

EvaluationMetrics evaluate_predictions(const FastWeightModel& model,
                                       const std::vector<PredictionRow>& rows, uint32_t top_k,
                                       const QualityWeights& weights, std::string* error) {
    EvaluationMetrics metrics;
    if (!model.initialized()) {
        if (error) *error = "onepass: model is not initialized";
        return metrics;
    }
    if (!validate_quality_weights(weights, error)) {
        return metrics;
    }
    const std::size_t vocab = static_cast<std::size_t>(model.config().vocab_size);
    const std::size_t n = rows.size();
    metrics.rows = n;
    if (n == 0 || vocab == 0) {
        if (error) error->clear();
        return metrics;
    }
    std::vector<float> logits;
    if (!model.forward_logits(rows, logits, error)) {
        return metrics;
    }
    std::vector<int32_t> labels(n, -1);
    for (std::size_t i = 0; i < n; ++i) {
        if (rows[i].target < 0 || static_cast<std::size_t>(rows[i].target) >= vocab) {
            if (error) *error = "onepass: evaluation row target out of vocab range";
            return metrics;
        }
        labels[i] = rows[i].target;
    }
    CrossEntropyResult ce;
    try {
        ce = cross_entropy_loss_grad(logits.data(), n, vocab, labels.data(), -1, nullptr, false);
    } catch (const std::exception& ex) {
        if (error) *error = std::string("onepass: evaluation cross entropy failed: ") + ex.what();
        return metrics;
    }
    metrics.loss = ce.loss;
    const double capped = std::min(ce.loss, 700.0);
    metrics.perplexity = std::exp(capped);

    const std::size_t take = std::max<std::size_t>(
        1, std::min<std::size_t>(static_cast<std::size_t>(top_k), vocab));
    std::size_t correct = 0;
    std::size_t keyword_rows = 0;
    std::size_t keyword_hits = 0;
    for (std::size_t i = 0; i < n; ++i) {
        const float* row = logits.data() + i * vocab;
        // Deterministic top-k selection: score desc, id asc.
        std::vector<std::pair<double, int32_t>> best;
        best.reserve(take);
        for (std::size_t v = 0; v < vocab; ++v) {
            const double score = static_cast<double>(row[v]);
            if (best.size() < take) {
                best.emplace_back(score, static_cast<int32_t>(v));
                for (std::size_t a = best.size() - 1; a > 0; --a) {
                    if (better_score(best[a].first, best[a].second, best[a - 1].first,
                                     best[a - 1].second)) {
                        std::swap(best[a], best[a - 1]);
                    } else {
                        break;
                    }
                }
            } else if (better_score(score, static_cast<int32_t>(v), best.back().first,
                                    best.back().second)) {
                best.back() = {score, static_cast<int32_t>(v)};
                for (std::size_t a = best.size() - 1; a > 0; --a) {
                    if (better_score(best[a].first, best[a].second, best[a - 1].first,
                                     best[a - 1].second)) {
                        std::swap(best[a], best[a - 1]);
                    } else {
                        break;
                    }
                }
            }
        }
        if (!best.empty() && best.front().second == rows[i].target) {
            ++correct;
        }
        if (rows[i].is_keyword_target) {
            ++keyword_rows;
            bool hit = false;
            for (const auto& b : best) {
                if (b.second == rows[i].target) {
                    hit = true;
                    break;
                }
            }
            if (hit) ++keyword_hits;
        }
    }
    metrics.accuracy = static_cast<double>(correct) / static_cast<double>(n);
    metrics.keyword_rows = keyword_rows;
    metrics.keyword_retention =
        keyword_rows > 0 ? static_cast<double>(keyword_hits) / static_cast<double>(keyword_rows)
                         : 0.0;

    const double ppl_component =
        (std::isfinite(metrics.perplexity) && metrics.perplexity > 0.0)
            ? 1.0 / metrics.perplexity
            : 0.0;
    double weight_sum = weights.accuracy + weights.perplexity;
    double score_sum = weights.accuracy * metrics.accuracy + weights.perplexity * ppl_component;
    if (keyword_rows > 0) {
        weight_sum += weights.keyword_retention;
        score_sum += weights.keyword_retention * metrics.keyword_retention;
    }
    metrics.quality_score =
        weight_sum > 0.0 ? std::max(0.0, std::min(1.0, score_sum / weight_sum)) : 0.0;
    if (error) error->clear();
    return metrics;
}

bool order_chunks_for_training(std::vector<TokenChunk>& chunks, const CurriculumConfig& cfg,
                               uint64_t seed, std::string* error) {
    auto fail = [&](const char* msg) {
        if (error) *error = msg;
        return false;
    };
    if (cfg.stages == 0) {
        return fail("onepass: curriculum stages must be >= 1");
    }
    if (cfg.strategy != CurriculumStrategy::Sequential &&
        cfg.strategy != CurriculumStrategy::DifficultyAscending &&
        cfg.strategy != CurriculumStrategy::WeightedRandom) {
        return fail("onepass: unknown curriculum strategy");
    }
    if (cfg.strategy == CurriculumStrategy::WeightedRandom) {
        for (const TokenChunk& c : chunks) {
            if (!finite_d(c.weight) || c.weight <= 0.0) {
                return fail("onepass: chunk weight must be finite and > 0 for weighted sampling");
            }
        }
    }
    const std::size_t n = chunks.size();
    if (cfg.strategy == CurriculumStrategy::DifficultyAscending) {
        std::stable_sort(chunks.begin(), chunks.end(), [](const TokenChunk& a, const TokenChunk& b) {
            if (a.difficulty != b.difficulty) return a.difficulty < b.difficulty;
            if (a.document_index != b.document_index) return a.document_index < b.document_index;
            return a.chunk_index < b.chunk_index;
        });
    } else if (cfg.strategy == CurriculumStrategy::WeightedRandom) {
        // Efraimidis-Spirakis weighted sampling without replacement:
        // key = u^(1/w) = exp(log(u)/w); sort descending.
        std::vector<std::pair<double, std::size_t>> keys;
        keys.reserve(n);
        SplitMix64 rng(SplitMix64::mix(seed, 0x574549474854ULL));
        for (std::size_t i = 0; i < n; ++i) {
            double u = rng.next_double();
            if (u <= 0.0) {
                u = 1.0e-300;
            }
            const double key = std::exp(std::log(u) / chunks[i].weight);
            keys.emplace_back(key, i);
        }
        std::stable_sort(keys.begin(), keys.end(),
                         [](const std::pair<double, std::size_t>& a,
                            const std::pair<double, std::size_t>& b) {
                             if (a.first != b.first) return a.first > b.first;
                             return a.second < b.second;
                         });
        std::vector<TokenChunk> ordered;
        ordered.reserve(n);
        for (const auto& k : keys) {
            ordered.push_back(std::move(chunks[k.second]));
        }
        chunks = std::move(ordered);
    }
    if (n > 0) {
        for (std::size_t i = 0; i < n; ++i) {
            uint64_t stage = (static_cast<uint64_t>(i) * cfg.stages) / static_cast<uint64_t>(n);
            if (stage >= cfg.stages) stage = cfg.stages - 1;
            chunks[i].curriculum_stage = static_cast<uint32_t>(stage);
        }
    }
    if (error) error->clear();
    return true;
}

}  // namespace qwan::train::onepass
