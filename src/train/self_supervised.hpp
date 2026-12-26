#pragma once

#include "types.hpp"

#include <cstddef>
#include <cstdint>
#include <string>
#include <vector>

namespace qwan::train {

enum class MaskPolicy : uint8_t {
    Keep = 0,    // selected position kept original token (10% branch)
    Mask = 1,    // selected position replaced by mask_token_id (80% branch)
    Random = 2,  // selected position replaced by a uniform random vocab token (10% branch)
};

struct MLMConfig {
    uint32_t vocab_size = 0;
    int32_t mask_token_id = 0;
    int32_t pad_token_id = 0;
    int32_t ignore_index = -100;
    float mask_prob = 0.15f;
    uint64_t seed = 0;
    bool protect_pad = true;
    bool ensure_at_least_one_mask = true;
    std::vector<int32_t> protected_token_ids;
};

bool validate_mlm_config(const MLMConfig& cfg, std::string* error = nullptr);

struct MLMExample {
    std::vector<int32_t> input_ids;
    std::vector<int32_t> labels;  // original token at selected positions, ignore_index elsewhere
    std::vector<uint32_t> selected_positions;
    std::vector<MaskPolicy> selected_policies;  // aligned with selected_positions
};

// Deterministic masked-language-model example builder. When explicit_positions
// is non-null, those positions are used as the selected set (deduplicated,
// sorted; positions that are pad/protected are skipped, out-of-range positions
// throw std::out_of_range). Otherwise positions are selected deterministically
// from `seed` with probability mask_prob over eligible tokens.
// Replacement follows the 80/10/10 policy in ascending position order:
//   r < 0.8 -> mask token; r < 0.9 -> uniform random vocab token id; else keep.
MLMExample mask_mlm_example(const std::vector<int32_t>& tokens, const MLMConfig& cfg,
                            uint64_t seed, const std::vector<uint32_t>* explicit_positions = nullptr);

// Generic flat token batch used by collation and the training loop.
struct TokenBatch {
    std::vector<int32_t> input_ids;       // [batch_size * seq_len]
    std::vector<int32_t> labels;          // [batch_size * seq_len]
    std::vector<int32_t> attention_mask;  // [batch_size * seq_len], 1 valid / 0 pad
    uint32_t batch_size = 0;
    uint32_t seq_len = 0;
};

// Collates MLM examples into a padded batch. Each sample's mask seed is derived
// deterministically from (seed, cfg.seed, sample_index, step). max_len > 0
// truncates each sequence to max_len before masking; seq_len is max_len when
// given, otherwise the longest resulting sequence. Padded positions get
// input=pad_token_id, label=ignore_index, attention_mask=0.
TokenBatch collate_mlm_batch(const std::vector<std::vector<int32_t>>& sequences,
                             const MLMConfig& cfg, uint64_t seed, uint64_t step = 0,
                             uint32_t max_len = 0);

struct CausalConfig {
    uint32_t vocab_size = 0;
    int32_t pad_token_id = 0;
    int32_t ignore_index = -100;
    bool ignore_pad_targets = true;
};

bool validate_causal_config(const CausalConfig& cfg, std::string* error = nullptr);

// Next-token masked shift: input = tokens[0..T-2], labels[i] = tokens[i+1]
// (or ignore_index when the target is pad/ignore or ignore_pad_targets holds).
// Sequences shorter than 2 tokens produce empty vectors.
void masked_shift(const std::vector<int32_t>& tokens, const CausalConfig& cfg,
                  std::vector<int32_t>& input_ids, std::vector<int32_t>& labels);

// Collates causal examples. `max_len` (when > 0) caps the number of shifted
// positions per sample. Output rows length is the longest capped example; pad
// rows use input=pad_token_id, label=ignore_index, attention_mask=0.
TokenBatch collate_causal_batch(const std::vector<std::vector<int32_t>>& sequences,
                                const CausalConfig& cfg, uint32_t max_len = 0);

struct CrossEntropyResult {
    double loss = 0.0;           // mean negative log-likelihood over valid rows
    uint64_t valid_tokens = 0;   // rows whose label is not ignore_index
};

// Stable softmax cross-entropy over logits [rows, vocab] and labels [rows].
// Rows with label == ignore_index contribute neither loss nor gradient.
// If grad_logits is non-null it has rows*vocab elements: when accumulate_grad
// is false the whole gradient buffer is overwritten (ignored rows zeroed);
// when true the gradient is added. Out-of-range labels throw
// std::invalid_argument. With zero valid rows, loss is 0 and gradients are
// zeroed in overwrite mode.
CrossEntropyResult cross_entropy_loss_grad(const float* logits, std::size_t rows,
                                           std::size_t vocab, const int32_t* labels,
                                           int32_t ignore_index, float* grad_logits,
                                           bool accumulate_grad = false);

CrossEntropyResult causal_loss_grad(const float* logits, std::size_t rows, std::size_t vocab,
                                    const int32_t* labels, const CausalConfig& cfg,
                                    float* grad_logits, bool accumulate_grad = false);

// Deterministic in-place Fisher-Yates shuffle.
void shuffle_indices(std::vector<std::size_t>& indices, uint64_t seed);

// Deterministic batching. When shuffle is true, indices are shuffled with
// `seed`; result is chunks of batch_size, optionally dropping the final short
// chunk.
std::vector<std::vector<std::size_t>> make_batches(std::size_t num_examples,
                                                   std::size_t batch_size, bool shuffle,
                                                   uint64_t seed, bool drop_last = false);

}  // namespace qwan::train
