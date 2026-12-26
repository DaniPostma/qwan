#ifndef QWAN_RUNTIME_ATTENTION_SEQUENCE_HPP
#define QWAN_RUNTIME_ATTENTION_SEQUENCE_HPP

// Sequence helpers for attention: packing/unpacking, padding, mask creation,
// segment ids for packed sequences, truncation/sliding-window chunking, and
// token batch descriptors.
//
// Mask convention:
//   * uint8 masks use 1 = blocked/masked, 0 = allowed.
//   * Packed attention masks are [total_tokens, total_tokens] row-major.
//   * PaddedBatch::attention_mask uses 1 = valid token, 0 = padding (common
//     tokenizer convention); PaddedBatch::key_padding_mask uses 1 = masked
//     padding (attention convention). They are complements.

#include <cstddef>
#include <cstdint>
#include <limits>
#include <vector>

#include "attention_types.hpp"

namespace qwan {
namespace runtime {
namespace attention {

enum class PaddingSide : int { Right = 0, Left = 1 };
enum class KeepSide : int { Left = 0, Right = 1 };

struct PackedSequence {
    std::vector<int32_t> tokens;       // flat token ids, length total
    std::vector<int32_t> segment_ids;  // [total], 0..num_sequences-1
    std::vector<int32_t> positions;    // [total], position within segment
    std::vector<int32_t> cu_seqlens;   // [num_sequences + 1], prefix sums
    std::vector<int32_t> lengths;      // [num_sequences]
    int32_t max_seq_len = 0;

    int32_t num_sequences() const {
        return cu_seqlens.empty() ? 0
                                  : static_cast<int32_t>(cu_seqlens.size()) - 1;
    }
    int32_t total_tokens() const {
        return cu_seqlens.empty() ? 0 : cu_seqlens.back();
    }
};

struct PaddedBatch {
    int32_t batch_size = 0;
    int32_t max_length = 0;
    int32_t pad_token_id = 0;
    PaddingSide side = PaddingSide::Right;
    std::vector<int32_t> tokens;              // [B, T]
    std::vector<int32_t> lengths;             // [B]
    std::vector<uint8_t> attention_mask;      // [B, T], 1 = valid
    std::vector<uint8_t> key_padding_mask;    // [B, T], 1 = blocked pad
    std::vector<int32_t> position_ids;        // [B, T], pad = 0
};

// Packs variable-length token sequences into one flat representation.
// If reset_positions_per_sequence is true, positions restart at 0 for each
// sequence; otherwise positions are continuous across the packed buffer.
PackedSequence pack_sequences(
    const std::vector<std::vector<int32_t>>& sequences,
    bool reset_positions_per_sequence = true);

// Unpacks tokens using cu_seqlens (lengths are also honored if cu_seqlens is
// empty by reconstructing prefix sums from lengths).
std::vector<std::vector<int32_t>> unpack_sequences(const PackedSequence& packed);

// Packs pre-tokenized input ids (each row is one sequence) into flat tokens
// with segment ids and positions.
PackedSequence pack_token_ids(const std::vector<std::vector<int32_t>>& sequences,
                              bool reset_positions_per_sequence = true);

// Builds segment ids [total] from cu_seqlens [N+1].
std::vector<int32_t> make_segment_ids(const std::vector<int32_t>& cu_seqlens);

// Pads variable-length sequences into dense [B, T] token batches.
// Empty input yields an empty batch. All-empty sequences still produce T=0.
PaddedBatch pad_sequences(const std::vector<std::vector<int32_t>>& sequences,
                          int32_t pad_token_id = 0,
                          PaddingSide side = PaddingSide::Right);

// Reverses pad_sequences using lengths and side.
std::vector<std::vector<int32_t>> unpad_sequences(const PaddedBatch& batch);

// Pads or truncates a single sequence to exactly target_len (truncation keeps
// the requested side; padding is added on the requested side).
std::vector<int32_t> pad_or_truncate_tokens(
    const std::vector<int32_t>& tokens, int32_t target_len,
    int32_t pad_token_id = 0, PaddingSide side = PaddingSide::Right);

// Truncates tokens to at most max_len keeping the leftmost or rightmost span.
std::vector<int32_t> truncate_tokens(const std::vector<int32_t>& tokens,
                                     int32_t max_len,
                                     KeepSide keep = KeepSide::Left);

// Splits tokens into sliding windows of length window_size with step stride.
// include_partial_tail controls whether a final shorter window is emitted.
std::vector<std::vector<int32_t>> chunk_sliding_window(
    const std::vector<int32_t>& tokens, int32_t window_size, int32_t stride,
    bool include_partial_tail = true);

// Creates key padding mask [B, max_key_len] with 1 = blocked padding, given
// per-sequence key lengths (valid tokens occupy the right side if
// left_padding is true, otherwise the left side).
std::vector<uint8_t> make_key_padding_mask(
    const std::vector<int32_t>& key_lengths, int32_t max_key_len,
    bool left_padding = false);

// Creates causal mask [q_len, k_len] with 1 = blocked where key j > past_len+i.
std::vector<uint8_t> make_causal_mask(int32_t q_len, int32_t k_len,
                                      int64_t past_len = 0);

// Creates a packed block-diagonal mask [total, total] with 1 = blocked:
// tokens from different segments cannot attend; when causal is true, token j
// > i is also blocked.
std::vector<uint8_t> make_packed_attention_mask(
    const std::vector<int32_t>& segment_ids, bool causal = true);

// Converts a blocked mask (1 = blocked) to an additive float mask where
// blocked entries receive block_value (default -infinity) and allowed entries
// are 0.0f.
std::vector<float> mask_to_additive(
    const std::vector<uint8_t>& blocked_mask,
    float block_value = -std::numeric_limits<float>::infinity());

// Builds a batched sequence descriptor from per-sequence query/past lengths.
// If slot_ids is empty, slots are 0..batch_size-1.
SequenceBatchDescriptor make_sequence_batch_descriptor(
    const std::vector<int32_t>& query_lens,
    const std::vector<int32_t>& past_lens, bool causal,
    const std::vector<int32_t>& slot_ids = {});

// Flattens only the valid tokens of a padded batch into a PackedSequence.
PackedSequence packed_from_padded(const PaddedBatch& batch,
                                  bool reset_positions_per_sequence = true);

}  // namespace attention
}  // namespace runtime
}  // namespace qwan

#endif  // QWAN_RUNTIME_ATTENTION_SEQUENCE_HPP
