#include "episode.hpp"

#include "../types.hpp"

#include <algorithm>
#include <cmath>
#include <limits>
#include <map>

namespace qwan::train::fewshot {

bool validate_episode_config(const EpisodeConfig& cfg, std::string* error) {
    if (cfg.ways == 0) {
        if (error) *error = "episode ways must be >= 1";
        return false;
    }
    if (cfg.shots == 0) {
        if (error) *error = "episode shots must be >= 1";
        return false;
    }
    if (cfg.queries_per_class == 0) {
        if (error) *error = "episode queries_per_class must be >= 1";
        return false;
    }
    if (cfg.class_token_base < 0) {
        if (error) *error = "episode class_token_base must be >= 0";
        return false;
    }
    if (cfg.query_token_offset < 0) {
        if (error) *error = "episode query_token_offset must be >= 0";
        return false;
    }
    if (cfg.separator_token_id < 0) {
        if (error) *error = "episode separator_token_id must be >= 0";
        return false;
    }
    const int64_t max_marker = static_cast<int64_t>(cfg.class_token_base) +
                               static_cast<int64_t>(cfg.query_token_offset) +
                               static_cast<int64_t>(cfg.ways) - 1;
    if (max_marker > static_cast<int64_t>(std::numeric_limits<int32_t>::max())) {
        if (error) *error = "episode class marker token id overflows int32";
        return false;
    }
    return true;
}

bool validate_example_pool(const std::vector<LabeledExample>& pool, std::string* error) {
    if (pool.empty()) {
        if (error) *error = "example pool is empty";
        return false;
    }
    bool seen_embedding = false;
    std::size_t dim = 0;
    for (std::size_t i = 0; i < pool.size(); ++i) {
        const auto& ex = pool[i];
        if (!ex.embedding.empty()) {
            if (!seen_embedding) {
                seen_embedding = true;
                dim = ex.embedding.size();
            } else if (ex.embedding.size() != dim) {
                if (error) *error = "example pool has inconsistent embedding dimensions";
                return false;
            }
            for (float v : ex.embedding) {
                if (!std::isfinite(v)) {
                    if (error) *error = "example pool contains non-finite embedding value";
                    return false;
                }
            }
        } else if (seen_embedding) {
            if (error) *error = "example pool mixes examples with and without embeddings";
            return false;
        }
    }
    return true;
}

void summarize_pool(const std::vector<LabeledExample>& pool,
                    std::vector<uint32_t>& class_ids,
                    std::vector<uint32_t>& counts_per_class) {
    std::map<uint32_t, uint32_t> counts;
    for (const auto& ex : pool) {
        ++counts[ex.class_id];
    }
    class_ids.clear();
    counts_per_class.clear();
    class_ids.reserve(counts.size());
    counts_per_class.reserve(counts.size());
    for (const auto& kv : counts) {
        class_ids.push_back(kv.first);
        counts_per_class.push_back(kv.second);
    }
}

bool Episode::has_embeddings() const {
    if (support.empty() && query.empty()) return false;
    for (const auto& ex : support) {
        if (ex.embedding.empty()) return false;
    }
    for (const auto& ex : query) {
        if (ex.embedding.empty()) return false;
    }
    return true;
}

bool Episode::has_tokens() const {
    if (support.empty() && query.empty()) return false;
    for (const auto& ex : support) {
        if (ex.tokens.empty()) return false;
    }
    for (const auto& ex : query) {
        if (ex.tokens.empty()) return false;
    }
    return true;
}

std::size_t Episode::embedding_dim() const {
    if (!support.empty()) return support.front().embedding.size();
    if (!query.empty()) return query.front().embedding.size();
    return 0;
}

EpisodicContextBuilder::EpisodicContextBuilder(EpisodeConfig config)
    : config_(config) {}

bool EpisodicContextBuilder::validate(std::string* error) const {
    return validate_episode_config(config_, error);
}

bool EpisodicContextBuilder::serialize_context(
    const EpisodeConfig& cfg,
    const std::vector<uint32_t>& class_ids,
    const std::vector<LabeledExample>& support,
    const std::vector<LabeledExample>& query,
    std::vector<int32_t>& context_tokens,
    std::vector<int32_t>& context_token_labels,
    std::vector<ContextSpan>& spans,
    std::string* error) {
    context_tokens.clear();
    context_token_labels.clear();
    spans.clear();

    if (!validate_episode_config(cfg, error)) return false;
    if (class_ids.size() != static_cast<std::size_t>(cfg.ways)) {
        if (error) *error = "serialize_context class_ids size does not match ways";
        return false;
    }
    auto local_index_for = [&](uint32_t global_class) -> int32_t {
        for (std::size_t i = 0; i < class_ids.size(); ++i) {
            if (class_ids[i] == global_class) return static_cast<int32_t>(i);
        }
        return -1;
    };

    if (cfg.bos_token_id >= 0) {
        context_tokens.push_back(cfg.bos_token_id);
        context_token_labels.push_back(-1);
    }

    auto append_group = [&](const std::vector<LabeledExample>& items, bool is_query) -> bool {
        for (const auto& ex : items) {
            const int32_t local = local_index_for(ex.class_id);
            if (local < 0) {
                if (error) *error = "serialize_context encountered unknown class id";
                return false;
            }
            const uint32_t offset = static_cast<uint32_t>(context_tokens.size());
            const int32_t marker = cfg.class_token_base +
                                   (is_query ? cfg.query_token_offset : 0) + local;
            context_tokens.push_back(marker);
            context_token_labels.push_back(local);
            for (int32_t tok : ex.tokens) {
                context_tokens.push_back(tok);
                context_token_labels.push_back(local);
            }
            context_tokens.push_back(cfg.separator_token_id);
            context_token_labels.push_back(-1);
            ContextSpan span;
            span.class_index = static_cast<uint32_t>(local);
            span.is_query = is_query;
            span.token_offset = offset;
            span.token_count = static_cast<uint32_t>(context_tokens.size()) - offset;
            spans.push_back(span);
        }
        return true;
    };

    if (!append_group(support, false)) return false;
    if (!append_group(query, true)) return false;

    if (cfg.max_context_tokens != 0 &&
        context_tokens.size() > static_cast<std::size_t>(cfg.max_context_tokens)) {
        if (error) *error = "episode context exceeds max_context_tokens";
        return false;
    }
    return true;
}

bool EpisodicContextBuilder::build_episode(const std::vector<LabeledExample>& pool,
                                           uint64_t episode_index,
                                           Episode& out,
                                           BudgetTracker* budget,
                                           std::string* error) const {
    if (!validate_episode_config(config_, error)) return false;
    if (!validate_example_pool(pool, error)) return false;

    std::map<uint32_t, std::vector<std::size_t>> by_class;
    for (std::size_t i = 0; i < pool.size(); ++i) {
        by_class[pool[i].class_id].push_back(i);
    }
    if (by_class.size() < static_cast<std::size_t>(config_.ways)) {
        if (error) *error = "example pool has fewer classes than episode ways";
        return false;
    }
    const std::size_t needed = static_cast<std::size_t>(config_.shots) +
                               static_cast<std::size_t>(config_.queries_per_class);
    for (const auto& kv : by_class) {
        if (kv.second.size() < needed) {
            if (error) *error = "example pool has too few examples for a class";
            return false;
        }
    }

    SplitMix64 rng(SplitMix64::mix(config_.seed, episode_index + 1));

    std::vector<uint32_t> available;
    available.reserve(by_class.size());
    for (const auto& kv : by_class) available.push_back(kv.first);
    // Fisher-Yates over sorted class ids for deterministic class selection.
    for (std::size_t i = available.size(); i > 1; --i) {
        const std::size_t j = static_cast<std::size_t>(rng.uniform_below(i));
        std::swap(available[i - 1], available[j]);
    }
    available.resize(config_.ways);

    Episode ep;
    ep.ways = config_.ways;
    ep.shots = config_.shots;
    ep.queries_per_class = config_.queries_per_class;
    ep.class_ids = available;

    for (uint32_t class_id : available) {
        std::vector<std::size_t> indices = by_class[class_id];
        for (std::size_t i = indices.size(); i > 1; --i) {
            const std::size_t j = static_cast<std::size_t>(rng.uniform_below(i));
            std::swap(indices[i - 1], indices[j]);
        }
        for (uint32_t s = 0; s < config_.shots; ++s) {
            ep.support.push_back(pool[indices[s]]);
        }
        for (uint32_t q = 0; q < config_.queries_per_class; ++q) {
            ep.query.push_back(pool[indices[config_.shots + q]]);
        }
    }

    if (!serialize_context(config_, ep.class_ids, ep.support, ep.query,
                           ep.context_tokens, ep.context_token_labels, ep.spans, error)) {
        return false;
    }

    if (budget != nullptr) {
        if (!budget->charge_episode_bundle(1, ep.example_count(), ep.context_tokens.size(),
                                           error)) {
            return false;
        }
    }
    out = std::move(ep);
    return true;
}

}  // namespace qwan::train::fewshot
