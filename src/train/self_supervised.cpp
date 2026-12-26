#include "self_supervised.hpp"

#include <algorithm>
#include <cmath>
#include <limits>
#include <stdexcept>

namespace qwan::train {

namespace {

bool finite_f(float v) { return std::isfinite(static_cast<double>(v)) != 0; }

bool is_protected_token(int32_t token, const MLMConfig& cfg) {
    if (cfg.protect_pad && token == cfg.pad_token_id) {
        return true;
    }
    for (int32_t id : cfg.protected_token_ids) {
        if (token == id) {
            return true;
        }
    }
    return false;
}

}  // namespace

bool validate_mlm_config(const MLMConfig& cfg, std::string* error) {
    auto fail = [&](const char* msg) {
        if (error) {
            *error = msg;
        }
        return false;
    };
    if (cfg.vocab_size == 0) {
        return fail("mlm: vocab_size must be >= 1");
    }
    if (cfg.mask_token_id < 0 || static_cast<uint32_t>(cfg.mask_token_id) >= cfg.vocab_size) {
        return fail("mlm: mask_token_id out of range");
    }
    if (cfg.pad_token_id < 0 || static_cast<uint32_t>(cfg.pad_token_id) >= cfg.vocab_size) {
        return fail("mlm: pad_token_id out of range");
    }
    if (!finite_f(cfg.mask_prob) || cfg.mask_prob <= 0.0f || cfg.mask_prob > 1.0f) {
        return fail("mlm: mask_prob must be in (0, 1]");
    }
    if (cfg.ignore_index >= 0 &&
        static_cast<uint32_t>(cfg.ignore_index) < cfg.vocab_size) {
        return fail("mlm: ignore_index collides with a vocab id");
    }
    for (int32_t id : cfg.protected_token_ids) {
        if (id < 0 || static_cast<uint32_t>(id) >= cfg.vocab_size) {
            return fail("mlm: protected_token_ids entry out of range");
        }
    }
    if (error) {
        error->clear();
    }
    return true;
}

MLMExample mask_mlm_example(const std::vector<int32_t>& tokens, const MLMConfig& cfg,
                            uint64_t seed, const std::vector<uint32_t>* explicit_positions) {
    std::string err;
    if (!validate_mlm_config(cfg, &err)) {
        throw std::invalid_argument(err);
    }
    const std::size_t n = tokens.size();
    MLMExample out;
    out.input_ids = tokens;
    out.labels.assign(n, cfg.ignore_index);

    std::vector<uint32_t> selected;
    if (explicit_positions != nullptr) {
        for (uint32_t pos : *explicit_positions) {
            if (static_cast<std::size_t>(pos) >= n) {
                throw std::out_of_range("mlm: explicit mask position out of range");
            }
        }
        std::vector<uint32_t> sorted = *explicit_positions;
        std::sort(sorted.begin(), sorted.end());
        sorted.erase(std::unique(sorted.begin(), sorted.end()), sorted.end());
        for (uint32_t pos : sorted) {
            if (!is_protected_token(tokens[pos], cfg)) {
                selected.push_back(pos);
            }
        }
    } else {
        SplitMix64 rng(seed);
        std::vector<uint32_t> candidates;
        candidates.reserve(n);
        for (std::size_t i = 0; i < n; ++i) {
            if (!is_protected_token(tokens[i], cfg)) {
                candidates.push_back(static_cast<uint32_t>(i));
            }
        }
        for (uint32_t pos : candidates) {
            const double u = rng.next_double();
            if (u < static_cast<double>(cfg.mask_prob)) {
                selected.push_back(pos);
            }
        }
        if (selected.empty() && cfg.ensure_at_least_one_mask && !candidates.empty()) {
            const uint64_t pick = rng.uniform_below(static_cast<uint64_t>(candidates.size()));
            selected.push_back(candidates[static_cast<std::size_t>(pick)]);
        }
        std::sort(selected.begin(), selected.end());
    }

    SplitMix64 rng(SplitMix64::mix(seed, 0x5245504C414345ULL));
    out.selected_positions = selected;
    out.selected_policies.reserve(selected.size());
    for (uint32_t pos : selected) {
        const int32_t original = tokens[pos];
        out.labels[pos] = original;
        const double r = rng.next_double();
        if (r < 0.8) {
            out.input_ids[pos] = cfg.mask_token_id;
            out.selected_policies.push_back(MaskPolicy::Mask);
        } else if (r < 0.9) {
            const uint32_t random_id = rng.uniform_u32(cfg.vocab_size);
            out.input_ids[pos] = static_cast<int32_t>(random_id);
            out.selected_policies.push_back(MaskPolicy::Random);
        } else {
            out.input_ids[pos] = original;
            out.selected_policies.push_back(MaskPolicy::Keep);
        }
    }
    return out;
}

TokenBatch collate_mlm_batch(const std::vector<std::vector<int32_t>>& sequences,
                             const MLMConfig& cfg, uint64_t seed, uint64_t step,
                             uint32_t max_len) {
    std::string err;
    if (!validate_mlm_config(cfg, &err)) {
        throw std::invalid_argument(err);
    }
    TokenBatch batch;
    batch.batch_size = static_cast<uint32_t>(sequences.size());
    std::size_t max_seq = 0;
    for (const auto& seq : sequences) {
        const std::size_t len =
            (max_len > 0 && seq.size() > max_len) ? max_len : seq.size();
        if (len > max_seq) {
            max_seq = len;
        }
    }
    std::size_t seq_len = max_len > 0 ? static_cast<std::size_t>(max_len) : max_seq;
    if (max_len > 0) {
        // Keep the explicit max_len shape even for empty input.
        seq_len = static_cast<std::size_t>(max_len);
    }
    batch.seq_len = static_cast<uint32_t>(seq_len);
    if (seq_len == 0 || sequences.empty()) {
        return batch;
    }
    const std::size_t total = sequences.size() * seq_len;
    batch.input_ids.assign(total, cfg.pad_token_id);
    batch.labels.assign(total, cfg.ignore_index);
    batch.attention_mask.assign(total, 0);

    for (std::size_t s = 0; s < sequences.size(); ++s) {
        std::vector<int32_t> tokens = sequences[s];
        if (max_len > 0 && tokens.size() > max_len) {
            tokens.resize(max_len);
        }
        const uint64_t sample_seed =
            SplitMix64::mix(SplitMix64::mix(seed, cfg.seed),
                            SplitMix64::mix(static_cast<uint64_t>(s), step));
        const MLMExample ex = mask_mlm_example(tokens, cfg, sample_seed, nullptr);
        const std::size_t base = s * seq_len;
        for (std::size_t t = 0; t < tokens.size(); ++t) {
            batch.input_ids[base + t] = ex.input_ids[t];
            batch.labels[base + t] = ex.labels[t];
            batch.attention_mask[base + t] =
                (tokens[t] != cfg.pad_token_id) ? 1 : 0;
        }
    }
    return batch;
}

bool validate_causal_config(const CausalConfig& cfg, std::string* error) {
    auto fail = [&](const char* msg) {
        if (error) {
            *error = msg;
        }
        return false;
    };
    if (cfg.vocab_size == 0) {
        return fail("causal: vocab_size must be >= 1");
    }
    if (cfg.pad_token_id < 0 || static_cast<uint32_t>(cfg.pad_token_id) >= cfg.vocab_size) {
        return fail("causal: pad_token_id out of range");
    }
    if (cfg.ignore_index >= 0 &&
        static_cast<uint32_t>(cfg.ignore_index) < cfg.vocab_size) {
        return fail("causal: ignore_index collides with a vocab id");
    }
    if (error) {
        error->clear();
    }
    return true;
}

void masked_shift(const std::vector<int32_t>& tokens, const CausalConfig& cfg,
                  std::vector<int32_t>& input_ids, std::vector<int32_t>& labels) {
    input_ids.clear();
    labels.clear();
    if (tokens.size() < 2) {
        return;
    }
    const std::size_t rows = tokens.size() - 1;
    input_ids.resize(rows);
    labels.resize(rows);
    for (std::size_t i = 0; i < rows; ++i) {
        input_ids[i] = tokens[i];
        const int32_t target = tokens[i + 1];
        if (target == cfg.ignore_index ||
            (cfg.ignore_pad_targets && target == cfg.pad_token_id)) {
            labels[i] = cfg.ignore_index;
        } else {
            labels[i] = target;
        }
    }
}

TokenBatch collate_causal_batch(const std::vector<std::vector<int32_t>>& sequences,
                                const CausalConfig& cfg, uint32_t max_len) {
    std::string err;
    if (!validate_causal_config(cfg, &err)) {
        throw std::invalid_argument(err);
    }
    TokenBatch batch;
    batch.batch_size = static_cast<uint32_t>(sequences.size());
    if (sequences.empty()) {
        return batch;
    }
    std::vector<std::vector<int32_t>> ex_inputs(sequences.size());
    std::vector<std::vector<int32_t>> ex_labels(sequences.size());
    std::size_t seq_len = 0;
    for (std::size_t s = 0; s < sequences.size(); ++s) {
        masked_shift(sequences[s], cfg, ex_inputs[s], ex_labels[s]);
        if (max_len > 0 && ex_inputs[s].size() > max_len) {
            ex_inputs[s].resize(max_len);
            ex_labels[s].resize(max_len);
        }
        if (ex_inputs[s].size() > seq_len) {
            seq_len = ex_inputs[s].size();
        }
    }
    batch.seq_len = static_cast<uint32_t>(seq_len);
    if (seq_len == 0) {
        return batch;
    }
    const std::size_t total = sequences.size() * seq_len;
    batch.input_ids.assign(total, cfg.pad_token_id);
    batch.labels.assign(total, cfg.ignore_index);
    batch.attention_mask.assign(total, 0);
    for (std::size_t s = 0; s < sequences.size(); ++s) {
        const std::size_t base = s * seq_len;
        for (std::size_t t = 0; t < ex_inputs[s].size(); ++t) {
            batch.input_ids[base + t] = ex_inputs[s][t];
            batch.labels[base + t] = ex_labels[s][t];
            batch.attention_mask[base + t] =
                (ex_inputs[s][t] != cfg.pad_token_id) ? 1 : 0;
        }
    }
    return batch;
}

CrossEntropyResult cross_entropy_loss_grad(const float* logits, std::size_t rows,
                                           std::size_t vocab, const int32_t* labels,
                                           int32_t ignore_index, float* grad_logits,
                                           bool accumulate_grad) {
    if (vocab == 0) {
        throw std::invalid_argument("cross_entropy: vocab must be >= 1");
    }
    const std::size_t total = rows * vocab;
    if (!accumulate_grad && grad_logits != nullptr) {
        std::fill(grad_logits, grad_logits + total, 0.0f);
    }
    CrossEntropyResult result;
    if (rows == 0) {
        return result;
    }
    if (logits == nullptr || labels == nullptr) {
        throw std::invalid_argument("cross_entropy: null logits or labels");
    }
    for (std::size_t r = 0; r < rows; ++r) {
        const int32_t lab = labels[r];
        if (lab == ignore_index) {
            continue;
        }
        if (lab < 0 || static_cast<std::size_t>(lab) >= vocab) {
            throw std::invalid_argument("cross_entropy: label out of vocab range");
        }
        result.valid_tokens += 1;
    }
    if (result.valid_tokens == 0) {
        return result;
    }
    const double inv = 1.0 / static_cast<double>(result.valid_tokens);
    double total_nll = 0.0;
    for (std::size_t r = 0; r < rows; ++r) {
        const int32_t lab = labels[r];
        if (lab == ignore_index) {
            continue;
        }
        const float* row = logits + r * vocab;
        double max_val = -std::numeric_limits<double>::infinity();
        for (std::size_t j = 0; j < vocab; ++j) {
            const double v = static_cast<double>(row[j]);
            if (v > max_val) {
                max_val = v;
            }
        }
        double sum_exp = 0.0;
        for (std::size_t j = 0; j < vocab; ++j) {
            sum_exp += std::exp(static_cast<double>(row[j]) - max_val);
        }
        const double log_sum = std::log(sum_exp);
        const double logit_label = static_cast<double>(row[static_cast<std::size_t>(lab)]);
        total_nll += (log_sum + max_val - logit_label);
        if (grad_logits != nullptr) {
            float* grow = grad_logits + r * vocab;
            for (std::size_t j = 0; j < vocab; ++j) {
                const double prob =
                    std::exp(static_cast<double>(row[j]) - max_val) / sum_exp;
                const double target = (j == static_cast<std::size_t>(lab)) ? 1.0 : 0.0;
                const double g = (prob - target) * inv;
                if (accumulate_grad) {
                    grow[j] += static_cast<float>(g);
                } else {
                    grow[j] = static_cast<float>(g);
                }
            }
        }
    }
    result.loss = total_nll * inv;
    return result;
}

CrossEntropyResult causal_loss_grad(const float* logits, std::size_t rows, std::size_t vocab,
                                    const int32_t* labels, const CausalConfig& cfg,
                                    float* grad_logits, bool accumulate_grad) {
    std::string err;
    if (!validate_causal_config(cfg, &err)) {
        throw std::invalid_argument(err);
    }
    if (vocab != static_cast<std::size_t>(cfg.vocab_size)) {
        throw std::invalid_argument("causal: logits vocab does not match config vocab_size");
    }
    return cross_entropy_loss_grad(logits, rows, vocab, labels, cfg.ignore_index,
                                   grad_logits, accumulate_grad);
}

void shuffle_indices(std::vector<std::size_t>& indices, uint64_t seed) {
    SplitMix64 rng(seed);
    const std::size_t n = indices.size();
    if (n < 2) {
        return;
    }
    for (std::size_t i = n - 1; i > 0; --i) {
        const uint64_t j = rng.uniform_below(static_cast<uint64_t>(i) + 1);
        std::swap(indices[i], indices[static_cast<std::size_t>(j)]);
    }
}

std::vector<std::vector<std::size_t>> make_batches(std::size_t num_examples,
                                                   std::size_t batch_size, bool shuffle,
                                                   uint64_t seed, bool drop_last) {
    if (batch_size == 0) {
        throw std::invalid_argument("make_batches: batch_size must be >= 1");
    }
    std::vector<std::size_t> indices(num_examples);
    for (std::size_t i = 0; i < num_examples; ++i) {
        indices[i] = i;
    }
    if (shuffle) {
        shuffle_indices(indices, seed);
    }
    std::vector<std::vector<std::size_t>> batches;
    for (std::size_t start = 0; start < num_examples; start += batch_size) {
        const std::size_t end = std::min(start + batch_size, num_examples);
        if (drop_last && (end - start) < batch_size) {
            break;
        }
        batches.emplace_back(indices.begin() + static_cast<std::ptrdiff_t>(start),
                             indices.begin() + static_cast<std::ptrdiff_t>(end));
    }
    return batches;
}

}  // namespace qwan::train
