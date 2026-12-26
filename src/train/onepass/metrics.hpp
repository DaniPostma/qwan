#pragma once

// A12 (Run 3) — Quality scoring, perplexity, keyword retention, plateau
// detection and curriculum ordering.

#include "types.hpp"

#include <string>
#include <vector>

namespace qwan::train::onepass {

class FastWeightModel;

bool validate_quality_weights(const QualityWeights& weights, std::string* error = nullptr);

// Evaluates rows against the model without gradient updates. Perplexity is
// exp(mean cross-entropy); accuracy is top-1; keyword_retention is the fraction
// of keyword-target rows whose target appears in the model's top-k predictions
// (0 when there are no keyword rows and keyword_rows is reported separately).
// quality_score is the weighted mean of available normalized components:
//   accuracy, keyword_retention (when keyword rows exist), 1/perplexity.
EvaluationMetrics evaluate_predictions(const FastWeightModel& model,
                                       const std::vector<PredictionRow>& rows, uint32_t top_k,
                                       const QualityWeights& weights,
                                       std::string* error = nullptr);

// Applies the curriculum strategy to the ingested chunks and assigns
// curriculum_stage = rank * stages / n. Deterministic given (chunks, seed).
bool order_chunks_for_training(std::vector<TokenChunk>& chunks, const CurriculumConfig& cfg,
                               uint64_t seed, std::string* error = nullptr);

}  // namespace qwan::train::onepass
