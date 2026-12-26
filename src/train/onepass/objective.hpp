#pragma once

// A12 (Run 3) — Objective row construction (next-token, MLM, keyword
// prediction) for one-pass chunk training.

#include "types.hpp"

#include <string>
#include <vector>

namespace qwan::train::onepass {

bool validate_objective_config(const OnePassObjective objective, const ObjectiveConfig& cfg,
                               std::string* error = nullptr);

// Builds deterministic prediction rows for one chunk. `stopword_ids` are
// excluded from keyword extraction; pad/mask/out-of-range tokens are never
// targets and are filtered from contexts. Row selection for MaskedLM is seeded
// from (seed, document_index, chunk_index); the result is independent of wall
// clock and training order.
std::vector<PredictionRow> build_prediction_rows(const TokenChunk& chunk, OnePassObjective objective,
                                                 const ObjectiveConfig& cfg, uint32_t vocab_size,
                                                 int32_t pad_token_id, int32_t mask_token_id,
                                                 uint64_t seed,
                                                 const std::vector<int32_t>& stopword_ids);

}  // namespace qwan::train::onepass
