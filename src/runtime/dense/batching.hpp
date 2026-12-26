// QWAN runtime dense kernels: batching, concat/split, padding, packing and
// masking helpers.
#pragma once

#include "types.hpp"

namespace qwan {
namespace dense {

// Simple batch descriptor for padded or packed variable-length sequences.
// lengths has batch_size entries. offsets is a prefix sum of size
// batch_size + 1: sequence i occupies token rows [offsets[i], offsets[i+1])
// in a packed layout.
struct BatchDescriptor {
    int64_t batch_size = 0;
    int64_t max_length = 0;
    int64_t total_tokens = 0;
    int64_t width = 1;  // trailing elements per token (1 for plain id streams)
    std::vector<int64_t> lengths;
    std::vector<int64_t> offsets;
};

Status make_batch_descriptor(const std::vector<int64_t>& lengths,
                             int64_t width, BatchDescriptor& out);

// Concatenate tensors along `axis` (negative axis supported). All parts must
// have the same rank, dtype and all non-axis dimensions; out must have the
// exact concatenated shape and matching dtype. Arbitrary strides supported.
Status concat_batches(const std::vector<ConstTensorView>& parts, int64_t axis,
                      const TensorView& out);

// Split input along `axis` into outputs with axis sizes `sizes`. The sizes
// must sum to input.shape[axis]; each out shape/dtype must match its slice.
Status split_batch(const ConstTensorView& input, int64_t axis,
                   const std::vector<int64_t>& sizes,
                   const std::vector<TensorView>& outs);

// Pad variable-length f32 sequences [L_i, trailing...] into
// padded_out [B, max_length, trailing...], filling with pad_value.
// Optionally reports lengths/offsets in desc.
Status pad_sequences_f32(const std::vector<ConstTensorView>& sequences,
                         const TensorView& padded_out, float pad_value = 0.0f,
                         BatchDescriptor* desc = nullptr);

// Same as pad_sequences_f32 for integer id tensors (I32 or I64).
Status pad_sequences_ids(const std::vector<ConstTensorView>& sequences,
                         const TensorView& padded_out, int64_t pad_id = 0,
                         BatchDescriptor* desc = nullptr);

// Pack variable-length sequences along the token axis (axis 0) into
// packed_out [sum L_i, trailing...]. Optionally reports the layout in desc.
Status pack_sequences(const std::vector<ConstTensorView>& sequences,
                      const TensorView& packed_out,
                      BatchDescriptor* desc = nullptr);

// Unpack packed rows back into preallocated outputs with the given lengths.
Status unpack_sequences(const ConstTensorView& packed,
                        const std::vector<int64_t>& lengths,
                        const std::vector<TensorView>& outs);

// Multiplicative padding mask [B, max_length]: 1 for valid tokens, 0 padding.
// mask_out may be F32, I32, I8 or U8 and may be strided.
Status build_padding_mask(const std::vector<int64_t>& lengths,
                          int64_t max_length, const TensorView& mask_out);

// Multiplicative causal mask [length, length]: 1 where col <= row, else 0.
Status build_causal_mask(int64_t length, const TensorView& mask_out);

// Additive causal mask [length, length] (f32): 0 where col <= row, neg_inf
// otherwise (e.g. -1e30f for masked softmax logits).
Status build_causal_additive_mask(int64_t length, const TensorView& mask_out,
                                  float neg_inf = -1e30f);

}  // namespace dense
}  // namespace qwan
