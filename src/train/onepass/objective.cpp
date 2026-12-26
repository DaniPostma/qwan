#include "objective.hpp"

#include <algorithm>
#include <cmath>
#include <cstddef>
#include <vector>

namespace qwan::train::onepass {

namespace {

bool finite_f(float v) { return std::isfinite(static_cast<double>(v)) != 0; }

bool valid_token_id(int32_t token, uint32_t vocab_size, int32_t pad_token_id,
                    int32_t mask_token_id) {
    if (token < 0 || static_cast<uint32_t>(token) >= vocab_size) {
        return false;
    }
    if (token == pad_token_id || token == mask_token_id) {
        return false;
    }
    return true;
}

void truncate_rows(std::vector<PredictionRow>& rows, uint32_t max_rows) {
    if (max_rows == 0 || rows.size() <= static_cast<std::size_t>(max_rows)) {
        return;
    }
    const std::size_t m = static_cast<std::size_t>(max_rows);
    const std::size_t n = rows.size();
    std::vector<PredictionRow> picked;
    picked.reserve(m);
    for (std::size_t k = 0; k < m; ++k) {
        const std::size_t idx = (k * n) / m;
        picked.push_back(std::move(rows[idx]));
    }
    rows = std::move(picked);
}

}  // namespace

bool validate_objective_config(const OnePassObjective objective, const ObjectiveConfig& cfg,
                               std::string* error) {
    auto fail = [&](const char* msg) {
        if (error) {
            *error = msg;
        }
        return false;
    };
    if (objective != OnePassObjective::NextToken && objective != OnePassObjective::MaskedLM &&
        objective != OnePassObjective::KnowledgePrediction) {
        return fail("onepass: unknown objective");
    }
    if (objective == OnePassObjective::MaskedLM &&
        (!finite_f(cfg.mask_prob) || cfg.mask_prob <= 0.0f || cfg.mask_prob > 1.0f)) {
        return fail("onepass: mask_prob must be in (0, 1]");
    }
    if (cfg.context_window == 0) {
        return fail("onepass: context_window must be >= 1");
    }
    if (objective == OnePassObjective::KnowledgePrediction && cfg.max_keywords == 0) {
        return fail("onepass: max_keywords must be >= 1 for KnowledgePrediction");
    }
    if (error) {
        error->clear();
    }
    return true;
}

std::vector<PredictionRow> build_prediction_rows(const TokenChunk& chunk, OnePassObjective objective,
                                                 const ObjectiveConfig& cfg, uint32_t vocab_size,
                                                 int32_t pad_token_id, int32_t mask_token_id,
                                                 uint64_t seed,
                                                 const std::vector<int32_t>& stopword_ids) {
    std::vector<PredictionRow> rows;
    const std::vector<int32_t>& tokens = chunk.tokens;
    const std::size_t n = tokens.size();
    if (n == 0 || vocab_size == 0) {
        return rows;
    }
    const uint64_t stream_seed =
        SplitMix64::mix(seed, SplitMix64::mix(chunk.document_index,
                                              static_cast<uint64_t>(chunk.chunk_index) + 1ULL));

    if (objective == OnePassObjective::NextToken) {
        rows.reserve(n);
        const std::size_t w = static_cast<std::size_t>(cfg.context_window);
        for (std::size_t i = 0; i < n; ++i) {
            const int32_t target = tokens[i];
            if (!valid_token_id(target, vocab_size, pad_token_id, mask_token_id)) {
                continue;
            }
            PredictionRow row;
            row.target = target;
            row.is_keyword_target = false;
            const std::size_t begin = (i > w) ? (i - w) : 0;
            // If i <= w we still want up to w prior tokens, all of [0, i).
            for (std::size_t j = begin; j < i; ++j) {
                if (valid_token_id(tokens[j], vocab_size, pad_token_id, mask_token_id)) {
                    row.context.push_back(tokens[j]);
                }
            }
            rows.push_back(std::move(row));
        }
        truncate_rows(rows, cfg.max_rows_per_chunk);
        return rows;
    }

    if (objective == OnePassObjective::MaskedLM) {
        std::vector<uint32_t> eligible;
        eligible.reserve(n);
        for (std::size_t i = 0; i < n; ++i) {
            if (valid_token_id(tokens[i], vocab_size, pad_token_id, mask_token_id)) {
                eligible.push_back(static_cast<uint32_t>(i));
            }
        }
        if (eligible.empty()) {
            return rows;
        }
        SplitMix64 rng(SplitMix64::mix(stream_seed, 0x4D4C4D53454CULL));
        std::vector<uint8_t> selected(n, 0);
        std::size_t selected_count = 0;
        for (uint32_t pos : eligible) {
            if (rng.next_double() < static_cast<double>(cfg.mask_prob)) {
                selected[pos] = 1;
                ++selected_count;
            }
        }
        if (selected_count == 0) {
            const uint64_t pick = rng.uniform_below(static_cast<uint64_t>(eligible.size()));
            selected[eligible[static_cast<std::size_t>(pick)]] = 1;
            ++selected_count;
        }
        for (std::size_t i = 0; i < n; ++i) {
            if (selected[i] == 0) {
                continue;
            }
            PredictionRow row;
            row.target = tokens[i];
            row.is_keyword_target = false;
            for (std::size_t j = 0; j < n; ++j) {
                if (j == i || selected[j] != 0) {
                    continue;
                }
                if (valid_token_id(tokens[j], vocab_size, pad_token_id, mask_token_id)) {
                    row.context.push_back(tokens[j]);
                }
            }
            rows.push_back(std::move(row));
        }
        truncate_rows(rows, cfg.max_rows_per_chunk);
        return rows;
    }

    // KnowledgePrediction: predict keywords from the remaining chunk context.
    std::vector<int32_t> excluded;
    excluded.reserve(stopword_ids.size() + 2);
    excluded.push_back(pad_token_id);
    excluded.push_back(mask_token_id);
    for (int32_t id : stopword_ids) {
        if (id >= 0 && static_cast<uint32_t>(id) < vocab_size) {
            excluded.push_back(id);
        }
    }
    const std::vector<uint32_t> keyword_positions =
        extract_keyword_positions(tokens, cfg.max_keywords, excluded);
    rows.reserve(keyword_positions.size());
    for (uint32_t pos : keyword_positions) {
        if (static_cast<std::size_t>(pos) >= n) {
            continue;
        }
        const int32_t target = tokens[pos];
        if (!valid_token_id(target, vocab_size, pad_token_id, mask_token_id)) {
            continue;
        }
        PredictionRow row;
        row.target = target;
        row.is_keyword_target = true;
        for (std::size_t j = 0; j < n; ++j) {
            if (j == static_cast<std::size_t>(pos)) {
                continue;
            }
            if (valid_token_id(tokens[j], vocab_size, pad_token_id, mask_token_id)) {
                row.context.push_back(tokens[j]);
            }
        }
        rows.push_back(std::move(row));
    }
    truncate_rows(rows, cfg.max_rows_per_chunk);
    return rows;
}

}  // namespace qwan::train::onepass
