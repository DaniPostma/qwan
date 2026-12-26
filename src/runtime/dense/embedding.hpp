// QWAN runtime dense kernels: embedding lookup, scatter-add backward, and
// quantized-table dequantization path.
#pragma once

#include "types.hpp"

namespace qwan {
namespace dense {

// Forward token-id embedding lookup.
//   ids:   integer tensor (DType::I32 or DType::I64), any rank >= 1
//   table: f32 [vocab, embedding_dim]
//   out:   f32 ids.shape + [embedding_dim]
// If skip_padding is true, positions whose id equals padding_id produce zeros
// instead of reading the table (the padding id may be outside [0, vocab)).
// scale multiplies every looked-up row (e.g. 1/sqrt(dim)).
Status embedding_forward(const ConstTensorView& ids,
                         const ConstTensorView& table, const TensorView& out,
                         float scale = 1.0f, int64_t padding_id = -1,
                         bool skip_padding = false);

// Backward scatter-add into grad_table (shape table.shape, f32).
// Accumulates scale * grad_out into the row for each token. Padding tokens
// (when skip_padding is true and the id equals padding_id) are skipped.
// Duplicate ids accumulate. grad_table is not zeroed by this function.
Status embedding_backward(const ConstTensorView& ids,
                          const ConstTensorView& grad_out,
                          const TensorView& grad_table, float scale = 1.0f,
                          int64_t padding_id = -1, bool skip_padding = false);

// Quantized embedding table descriptor. Storage is row-major [vocab, dim].
// Int8 elements are signed bytes. Int4 elements are signed two's-complement
// nibbles packed two per byte (element 0 = low nibble, element 1 = high
// nibble), each row starting on a fresh byte.
// Dequantization: value = (q - zero_point[row]) * scale[row].
// scales == nullptr means scale 1; zero_points == nullptr means zero point 0.
struct QuantEmbeddingTable {
    const uint8_t* data = nullptr;
    int64_t vocab = 0;
    int64_t dim = 0;
    bool int4 = false;
    const float* scales = nullptr;        // [vocab], nullable
    const float* zero_points = nullptr;   // [vocab], nullable
    int64_t row_stride_bytes = 0;         // 0 => ceil(dim/2) for int4, dim otherwise
};

Status validate_quant_embedding(const QuantEmbeddingTable& table,
                                std::string* error = nullptr);

// Dequantize one element of a quantized embedding table.
float quant_embedding_lookup(const QuantEmbeddingTable& table, int64_t row,
                             int64_t col);

// Quantized forward lookup: dequantizes rows on the fly into out.
// Same ids/out conventions and padding/scale behavior as embedding_forward.
Status embedding_forward_quantized(const ConstTensorView& ids,
                                   const QuantEmbeddingTable& table,
                                   const TensorView& out, float scale = 1.0f,
                                   int64_t padding_id = -1,
                                   bool skip_padding = false);

}  // namespace dense
}  // namespace qwan
