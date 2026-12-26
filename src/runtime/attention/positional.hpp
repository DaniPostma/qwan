#ifndef QWAN_RUNTIME_ATTENTION_POSITIONAL_HPP
#define QWAN_RUNTIME_ATTENTION_POSITIONAL_HPP

// Positional encodings: sinusoidal, learned position embeddings, RoPE
// (rotate-half and interleaved, forward + backward), and ALiBi slopes/bias.
// C++17 standard library only.

#include <cstdint>
#include <vector>

#include "attention_types.hpp"

namespace qwan {
namespace runtime {
namespace attention {

// Sinusoidal encoding using pair index i in [0, dim/2):
//   angle = pos / base^(2*i / dim)
//   out[p, 2*i] = sin(angle), out[p, 2*i+1] = cos(angle)
// If dim is odd the final column receives sin of the last pair angle.
// Returns a row-major [length, dim] buffer. Positions are offset + row index.
std::vector<float> sinusoidal_positional_encoding(int64_t length, int64_t dim,
                                                  int64_t offset = 0,
                                                  float base = 10000.0f);

// Same encoding for explicit positions. out must have numel
// positions.size() * dim.
Status fill_sinusoidal_positions(const std::vector<int64_t>& positions,
                                 int64_t dim, const MutableTensorView& out,
                                 float base = 10000.0f);

// Adds a learned position embedding table [max_pos, D] to x [B, T, D]:
//   out[b, t, d] = x[b, t, d] + table[offset + t, d]
// out must have the same numel as x; alias (out.data == x.data) is allowed.
Status add_learned_position_embeddings(const TensorView& x,
                                       const TensorView& table, int64_t offset,
                                       const MutableTensorView& out);

// Accumulates gradients from grad_out [B, T, D] into grad_table [max_pos, D]:
//   grad_table[offset + t, d] += sum_b grad_out[b, t, d]
// Existing values in grad_table are preserved (accumulation).
Status add_learned_position_embeddings_backward(const TensorView& grad_out,
                                                int64_t max_pos, int64_t offset,
                                                const MutableTensorView& grad_table);

enum class RopeStyle : int {
    RotateHalf = 0,   // pairs (i, i + D/2)
    Interleaved = 1   // pairs (2*i, 2*i + 1)
};

struct RopeConfig {
    int64_t head_dim = 0;
    RopeStyle style = RopeStyle::RotateHalf;
    float base = 10000.0f;
};

// Applies rotary position embedding over tensors shaped [B, T, H, D] or
// [T, H, D]. positions holds one integer per token (size B*T), laid out
// [B, T]. D must equal cfg.head_dim and be even. out has the same numel as x.
// In-place operation (out.data == x.data) is supported.
Status rope_forward(const TensorView& x, const std::vector<int64_t>& positions,
                    const RopeConfig& cfg, const MutableTensorView& out);

// Exact transpose/inverse of rope_forward (negated sine terms). Used for
// backpropagation through RoPE (RoPE is orthogonal, so the backward rotation
// uses the inverse angle). Same shape/layout rules as rope_forward.
Status rope_backward(const TensorView& x,
                     const std::vector<int64_t>& positions,
                     const RopeConfig& cfg, const MutableTensorView& out);

// ALiBi per-head slopes: slope[h] = 2^(-8 * (h + 1) / num_heads).
std::vector<float> alibi_slopes(int num_heads);

// Builds ALiBi bias [H, Tq, Tk]: bias[h, i, j] = -slope[h] * (qpos - j)
// with qpos = past_len + i. If causal is true, positions j > qpos are set to
// -infinity (blocked). out.numel() must equal slopes.size() * Tq * Tk.
Status build_alibi_bias(const std::vector<float>& slopes, int64_t q_len,
                        int64_t k_len, int64_t past_len, bool causal,
                        const MutableTensorView& out);

}  // namespace attention
}  // namespace runtime
}  // namespace qwan

#endif  // QWAN_RUNTIME_ATTENTION_POSITIONAL_HPP
