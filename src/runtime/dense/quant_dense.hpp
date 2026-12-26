// QWAN runtime dense kernels: int8 / int4 quantized dense matmul with
// dequantization on the fly, f32 accumulation, fused bias and activation.
#pragma once

#include "linear.hpp"
#include "types.hpp"

namespace qwan {
namespace dense {

enum class QuantFormat : uint8_t {
    Int8 = 0,  // signed int8, one byte per element
    Int4,      // signed two's-complement int4, packed two per byte (low first)
};

enum class QuantGranularity : uint8_t {
    PerTensor = 0,
    PerRow,
    PerColumn,
};

// Quantized matrix stored row-major as [rows, cols] (contiguous rows).
//   PerTensor: scales/zero_points length 1
//   PerRow:    length rows
//   PerColumn: length cols
// scales must be supplied; zero_points may be nullptr (meaning all zero).
// Dequantized value: (q - zero_point) * scale.
struct QuantMatrix {
    const void* data = nullptr;
    QuantFormat format = QuantFormat::Int8;
    QuantGranularity granularity = QuantGranularity::PerRow;
    int64_t rows = 0;
    int64_t cols = 0;
    const float* scales = nullptr;
    const float* zero_points = nullptr;
};

size_t quant_scale_count(const QuantMatrix& m);
Status validate_quant_matrix(const QuantMatrix& m, std::string* error = nullptr);

// Raw signed quantized integer value in [-128,127] (int8) or [-8,7] (int4).
int32_t quant_raw_value(const QuantMatrix& m, int64_t r, int64_t c);
// Dequantized f32 value at (r, c).
float quant_matrix_value(const QuantMatrix& m, int64_t r, int64_t c);
// Materialize the full f32 matrix [rows, cols] into out.
Status dequantize_matrix(const QuantMatrix& m, const TensorView& out,
                         int num_threads = 1);

struct QuantMatMulOptions {
    // When true, B is stored as [N, K] (a linear weight, natural for per-row
    // output-channel quantization). When false, B is stored as [K, N].
    bool transpose_b = true;
    int num_threads = 1;
    Activation activation = Activation::None;
};

// Quantized matmul with f32 activations:
//   A: f32 [..., M, K]
//   B: quantized stored [N, K] if transpose_b, else [K, N]
//   bias: optional f32 [N]
//   C: f32 [..., M, N] = activation(A @ op(B) + bias)
// Leading batch dims of A and C must match (no batch broadcast).
Status quant_matmul_f32(const ConstTensorView& a, const QuantMatrix& b,
                        const float* bias, const TensorView& c,
                        const QuantMatMulOptions& opts = QuantMatMulOptions{});

// Convenience affine quantized linear: x @ W^T + b with W stored [out, in].
Status quant_linear_forward(const ConstTensorView& x, const QuantMatrix& weight,
                            const float* bias, const TensorView& out,
                            Activation activation = Activation::None,
                            int num_threads = 1);

// Quantized int8 activation tensor (symmetric per-row, zero point 0).
// data is row-major [rows, cols] with row_stride elements per row.
struct QuantizedActivation {
    const int8_t* data = nullptr;
    int64_t rows = 0;
    int64_t cols = 0;
    int64_t row_stride = 0;      // 0 => cols
    const float* row_scales = nullptr;  // [rows], required
};

Status validate_quantized_activation(const QuantizedActivation& a,
                                     std::string* error = nullptr);

// Quantize f32 x [..., K] into q_out (i8, same shape, contiguous) and
// scales_out (f32 [leading product], strided ok). Symmetric per-row int8:
// scale = max(abs(row)) / 127 (or 1 for all-zero rows); q in [-127, 127].
Status quantize_activation_int8(const ConstTensorView& x,
                                const TensorView& q_out,
                                const TensorView& scales_out);

// int8 activation x quantized weight -> f32 output (int8/int64 dot path where
// the weight granularity is constant along K, otherwise f32 dequant fallback).
//   a: int8 [M, K]
//   b: quantized [N, K] if transpose_b else [K, N]
//   out: f32 [M, N]
Status quant_matmul_int8_f32(const QuantizedActivation& a,
                             const QuantMatrix& b, const float* bias,
                             const TensorView& out,
                             const QuantMatMulOptions& opts = QuantMatMulOptions{});

}  // namespace dense
}  // namespace qwan
