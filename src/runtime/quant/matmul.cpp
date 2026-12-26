#include "matmul.hpp"

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <limits>
#include <thread>
#include <utility>
#include <vector>

namespace qwan {
namespace quant {
namespace {

uint8_t code_bits_of(const CodecSpec& spec) {
    switch (spec.codec) {
        case CodecId::Int2: return 2;
        case CodecId::Int3: return 3;
        case CodecId::Int4: return 4;
        case CodecId::Int8: return 8;
        case CodecId::BlockFp: return spec.block_fp.mantissa_bits;
    }
    return 0;
}

int resolve_threads(int num_threads, int64_t tasks) {
    if (tasks <= 1) return 1;
    int nt = num_threads;
    if (nt <= 0) {
        const unsigned hc = std::thread::hardware_concurrency();
        nt = hc == 0 ? 1 : static_cast<int>(hc);
    }
    if (nt < 1) nt = 1;
    if (static_cast<int64_t>(nt) > tasks) nt = static_cast<int>(tasks);
    return nt;
}

template <typename Fn>
void parallel_ranges(int64_t count, int num_threads, Fn&& fn) {
    if (count <= 0) return;
    const int nt = resolve_threads(num_threads, count);
    if (nt <= 1) {
        fn(int64_t(0), count, 0);
        return;
    }
    std::vector<std::thread> threads;
    threads.reserve(static_cast<size_t>(nt - 1));
    for (int t = 1; t < nt; ++t) {
        const int64_t lo = count * t / nt;
        const int64_t hi = count * (t + 1) / nt;
        threads.emplace_back([&, lo, hi, t]() { fn(lo, hi, t); });
    }
    fn(int64_t(0), count / nt, 0);
    for (auto& th : threads) th.join();
}

struct DecodedWeights {
    TensorLayout layout;
    std::vector<float> scales;
    std::vector<int32_t> zero_points;
};

Status decode_weights(const QuantizedMatrixRef& ref, DecodedWeights& out) {
    Status s = validate_ref(ref);
    if (!s.ok()) return s;
    s = compute_tensor_layout(ref.spec, ref.rows, ref.cols, out.layout);
    if (!s.ok()) return s;
    s = decode_scales(ref.spec, ref.scales, ref.scales_size,
                      out.layout.scale_count, out.scales);
    if (!s.ok()) return s;
    out.zero_points.clear();
    if (!ref.spec.symmetric) {
        s = decode_zero_points(ref.spec, ref.zero_points, ref.zero_points_size,
                               out.layout.zero_point_count, out.zero_points);
        if (!s.ok()) return s;
    }
    return Status::success();
}

inline void meta_for(const CodecSpec& spec, const TensorLayout& layout,
                     int64_t row, int64_t col, const float* scales,
                     const int32_t* zps, float& scale, int32_t& zp) {
    int64_t gidx = 0;
    if (spec.granularity == Granularity::PerTensor) {
        gidx = 0;
    } else if (spec.granularity == Granularity::PerChannel) {
        gidx = row;
    } else {
        gidx = row * layout.groups_per_row +
               col / static_cast<int64_t>(spec.group_size);
    }
    scale = scales[static_cast<size_t>(gidx)];
    zp = spec.symmetric ? 0 : zps[static_cast<size_t>(gidx)];
}

inline int32_t read_code_unchecked(const QuantizedMatrixRef& ref, uint8_t bits,
                                   int64_t row, int64_t col,
                                   int64_t sequential_stride) {
    uint64_t bit_offset = 0;
    if (ref.layout == WeightLayout::Sequential) {
        bit_offset =
            static_cast<uint64_t>(row) * static_cast<uint64_t>(sequential_stride) * 8u +
            static_cast<uint64_t>(col) * bits;
    } else if (ref.layout == WeightLayout::Interleaved) {
        const int64_t col_blocks = ceil_div_i64(ref.cols, 8);
        const int64_t slot =
            ((row / 4) * col_blocks + (col / 8)) * 32 + (col % 8) * 4 + (row % 4);
        bit_offset = static_cast<uint64_t>(slot) * bits;
    } else {
        const int64_t col_blocks = ceil_div_i64(ref.cols, 8);
        const int64_t slot =
            ((row / 8) * col_blocks + (col / 8)) * 64 + (row % 8) * 8 + (col % 8);
        bit_offset = static_cast<uint64_t>(slot) * bits;
    }
    const uint32_t raw = read_packed_bits(ref.payload, bit_offset, bits);
    return sign_extend_bits(raw, bits);
}

template <uint8_t Bits>
float dot_row_f32_transpose_seq(const float* a_row, const uint8_t* b_row,
                                int64_t b_row_index, int64_t k,
                                const CodecSpec& spec,
                                const TensorLayout& layout, const float* scales,
                                const int32_t* zps) {
    float acc = 0.0f;
    const int64_t gpr = layout.groups_per_row;
    for (int64_t gslot = 0; gslot < gpr; ++gslot) {
        int64_t gidx = 0;
        int64_t cb = 0;
        int64_t ce = k;
        if (spec.granularity == Granularity::PerTensor) {
            gidx = 0;
            cb = 0;
            ce = k;
        } else if (spec.granularity == Granularity::PerChannel) {
            gidx = b_row_index;
            cb = 0;
            ce = k;
        } else {
            gidx = b_row_index * gpr + gslot;
            cb = gslot * static_cast<int64_t>(spec.group_size);
            ce = std::min<int64_t>(
                cb + static_cast<int64_t>(spec.group_size), k);
        }
        const float scale = scales[static_cast<size_t>(gidx)];
        const float zp_f =
            spec.symmetric ? 0.0f : static_cast<float>(zps[static_cast<size_t>(gidx)]);
        for (int64_t c = cb; c < ce; ++c) {
            const uint32_t raw = read_packed_bits(
                b_row, static_cast<uint64_t>(c) * Bits, Bits);
            const int32_t q = sign_extend_bits(raw, Bits);
            acc += a_row[c] * ((static_cast<float>(q) - zp_f) * scale);
        }
    }
    return acc;
}

float dot_f32_generic(const float* a_row, int64_t k,
                      const QuantizedMatrixRef& b, bool transpose_b,
                      int64_t out_col, uint8_t bits, int64_t seq_stride,
                      const CodecSpec& spec, const TensorLayout& layout,
                      const float* scales, const int32_t* zps) {
    float acc = 0.0f;
    for (int64_t t = 0; t < k; ++t) {
        const int64_t row = transpose_b ? out_col : t;
        const int64_t col = transpose_b ? t : out_col;
        float scale = 1.0f;
        int32_t zp = 0;
        meta_for(spec, layout, row, col, scales, zps, scale, zp);
        const int32_t q =
            read_code_unchecked(b, bits, row, col, seq_stride);
        acc += a_row[t] *
               ((static_cast<float>(q) - static_cast<float>(zp)) * scale);
    }
    return acc;
}

template <uint8_t Bits>
double dot_row_int8_transpose_seq(const int8_t* a_row,
                                  const uint8_t* b_row, int64_t b_row_index,
                                  int64_t k, const CodecSpec& spec,
                                  const TensorLayout& layout,
                                  const float* scales, const int32_t* zps) {
    double acc = 0.0;
    const int64_t gpr = layout.groups_per_row;
    for (int64_t gslot = 0; gslot < gpr; ++gslot) {
        int64_t gidx = 0;
        int64_t cb = 0;
        int64_t ce = k;
        if (spec.granularity == Granularity::PerTensor) {
            gidx = 0;
            cb = 0;
            ce = k;
        } else if (spec.granularity == Granularity::PerChannel) {
            gidx = b_row_index;
            cb = 0;
            ce = k;
        } else {
            gidx = b_row_index * gpr + gslot;
            cb = gslot * static_cast<int64_t>(spec.group_size);
            ce = std::min<int64_t>(
                cb + static_cast<int64_t>(spec.group_size), k);
        }
        const float scale = scales[static_cast<size_t>(gidx)];
        const int32_t zp =
            spec.symmetric ? 0 : zps[static_cast<size_t>(gidx)];
        int64_t sum_qa_qb = 0;
        int64_t sum_qa = 0;
        for (int64_t c = cb; c < ce; ++c) {
            const uint32_t raw = read_packed_bits(
                b_row, static_cast<uint64_t>(c) * Bits, Bits);
            const int32_t qb = sign_extend_bits(raw, Bits);
            const int32_t qa = static_cast<int32_t>(a_row[c]);
            sum_qa_qb += static_cast<int64_t>(qa) * static_cast<int64_t>(qb);
            sum_qa += static_cast<int64_t>(qa);
        }
        const double corrected =
            static_cast<double>(sum_qa_qb) -
            static_cast<double>(zp) * static_cast<double>(sum_qa);
        acc += corrected * static_cast<double>(scale);
    }
    return acc;
}

double dot_int8_generic(const int8_t* a_row, int64_t k,
                        const QuantizedMatrixRef& b, bool transpose_b,
                        int64_t out_col, uint8_t bits, int64_t seq_stride,
                        const CodecSpec& spec, const TensorLayout& layout,
                        const float* scales, const int32_t* zps) {
    double acc = 0.0;
    for (int64_t t = 0; t < k; ++t) {
        const int64_t row = transpose_b ? out_col : t;
        const int64_t col = transpose_b ? t : out_col;
        float scale = 1.0f;
        int32_t zp = 0;
        meta_for(spec, layout, row, col, scales, zps, scale, zp);
        const int32_t q = read_code_unchecked(b, bits, row, col, seq_stride);
        const double weight =
            (static_cast<double>(q) - static_cast<double>(zp)) *
            static_cast<double>(scale);
        acc += static_cast<double>(a_row[t]) * weight;
    }
    return acc;
}

}  // namespace

Status quant_matmul_f32(const float* a, int64_t m, int64_t k,
                        const QuantizedMatrixRef& b, int64_t n,
                        const float* bias, float* c,
                        const QuantMatMulOptions& opts) {
    if (m < 0 || k < 0 || n < 0) {
        return Status::error(StatusCode::InvalidArgument, "negative matmul shape");
    }
    if (opts.activation != ActivationKind::None &&
        opts.activation != ActivationKind::ReLU &&
        opts.activation != ActivationKind::GELU &&
        opts.activation != ActivationKind::SiLU) {
        return Status::error(StatusCode::InvalidArgument,
                             "unknown activation kind");
    }
    if (opts.transpose_b) {
        if (b.rows != n || b.cols != k) {
            return Status::error(StatusCode::ShapeMismatch,
                                 "B shape must be [N,K] for transpose_b");
        }
    } else if (b.rows != k || b.cols != n) {
        return Status::error(StatusCode::ShapeMismatch,
                             "B shape must be [K,N] when transpose_b is false");
    }
    int64_t tasks = 0;
    if (!checked_mul_i64(m, n, tasks)) {
        return Status::error(StatusCode::Overflow, "output element count overflow");
    }
    if (m > 0 && k > 0 && a == nullptr) {
        return Status::error(StatusCode::InvalidArgument, "null activation A");
    }
    if (tasks > 0 && c == nullptr) {
        return Status::error(StatusCode::InvalidArgument, "null output C");
    }
    DecodedWeights dw;
    Status s = decode_weights(b, dw);
    if (!s.ok()) return s;
    if (tasks == 0) return Status::success();
    const uint8_t bits = code_bits_of(b.spec);
    const int64_t seq_stride = dw.layout.row_payload_stride;
    const bool fast_seq_transpose =
        opts.transpose_b && k > 0 && b.layout == WeightLayout::Sequential;
    const CodecSpec spec = b.spec;
    const auto& layout = dw.layout;
    const float* scales = dw.scales.data();
    const int32_t* zps = dw.zero_points.data();
    const bool symmetric = spec.symmetric;
    float* out = c;
    const int64_t cols_out = n;
    const float* bias_ptr = bias;
    const ActivationKind act = opts.activation;

    parallel_ranges(tasks, opts.num_threads,
                    [&](int64_t lo, int64_t hi, int) {
                        for (int64_t task = lo; task < hi; ++task) {
                            const int64_t row = task / cols_out;
                            const int64_t out_col = task % cols_out;
                            const float* a_row =
                                (a != nullptr) ? (a + row * k) : nullptr;
                            float acc = 0.0f;
                            bool fast_done = false;
                            if (fast_seq_transpose) {
                                const uint8_t* b_row =
                                    b.payload + static_cast<size_t>(out_col) *
                                                    static_cast<size_t>(seq_stride);
                                switch (bits) {
                                    case 2:
                                        acc = dot_row_f32_transpose_seq<2>(
                                            a_row, b_row, out_col, k, spec,
                                            layout, scales, zps);
                                        fast_done = true;
                                        break;
                                    case 3:
                                        acc = dot_row_f32_transpose_seq<3>(
                                            a_row, b_row, out_col, k, spec,
                                            layout, scales, zps);
                                        fast_done = true;
                                        break;
                                    case 4:
                                        acc = dot_row_f32_transpose_seq<4>(
                                            a_row, b_row, out_col, k, spec,
                                            layout, scales, zps);
                                        fast_done = true;
                                        break;
                                    case 5:
                                        acc = dot_row_f32_transpose_seq<5>(
                                            a_row, b_row, out_col, k, spec,
                                            layout, scales, zps);
                                        fast_done = true;
                                        break;
                                    case 6:
                                        acc = dot_row_f32_transpose_seq<6>(
                                            a_row, b_row, out_col, k, spec,
                                            layout, scales, zps);
                                        fast_done = true;
                                        break;
                                    case 8:
                                        acc = dot_row_f32_transpose_seq<8>(
                                            a_row, b_row, out_col, k, spec,
                                            layout, scales, zps);
                                        fast_done = true;
                                        break;
                                    default:
                                        break;
                                }
                            }
                            if (!fast_done) {
                                acc = dot_f32_generic(
                                    a_row, k, b, opts.transpose_b, out_col, bits,
                                    seq_stride, spec, layout, scales, zps);
                            }
                            if (bias_ptr != nullptr) acc += bias_ptr[out_col];
                            out[task] = apply_activation_scalar(acc, act);
                        }
                    });
    (void)symmetric;
    return Status::success();
}

Status quant_gemv_f32(const float* x, int64_t k,
                      const QuantizedMatrixRef& weight, int64_t out_dim,
                      const float* bias, float* out, ActivationKind activation,
                      int num_threads) {
    QuantMatMulOptions opts;
    opts.transpose_b = true;
    opts.num_threads = num_threads;
    opts.activation = activation;
    return quant_matmul_f32(x, 1, k, weight, out_dim, bias, out, opts);
}

Status quant_linear_f32(const float* x, int64_t rows, int64_t in_dim,
                        const QuantizedMatrixRef& weight, int64_t out_dim,
                        const float* bias, float* out, ActivationKind activation,
                        int num_threads) {
    if (rows < 0 || in_dim < 0 || out_dim < 0) {
        return Status::error(StatusCode::InvalidArgument, "negative linear shape");
    }
    if (weight.rows != out_dim || weight.cols != in_dim) {
        return Status::error(StatusCode::ShapeMismatch,
                             "linear weight must be [out_dim, in_dim]");
    }
    QuantMatMulOptions opts;
    opts.transpose_b = true;
    opts.num_threads = num_threads;
    opts.activation = activation;
    return quant_matmul_f32(x, rows, in_dim, weight, out_dim, bias, out, opts);
}

Status quant_matmul_int8_activation_f32(const QuantizedActivation& a,
                                        const QuantizedMatrixRef& b, int64_t n,
                                        const float* bias, float* out,
                                        const QuantMatMulOptions& opts) {
    if (a.rows < 0 || a.cols < 0 || n < 0) {
        return Status::error(StatusCode::InvalidArgument, "negative matmul shape");
    }
    if (opts.activation != ActivationKind::None &&
        opts.activation != ActivationKind::ReLU &&
        opts.activation != ActivationKind::GELU &&
        opts.activation != ActivationKind::SiLU) {
        return Status::error(StatusCode::InvalidArgument,
                             "unknown activation kind");
    }
    const int64_t m = a.rows;
    const int64_t k = a.cols;
    int64_t a_numel_chk = 0;
    if (!checked_mul_i64(m, k, a_numel_chk)) {
        return Status::error(StatusCode::Overflow, "activation size overflow");
    }
    if (a.data.size() != static_cast<size_t>(a_numel_chk)) {
        return Status::error(StatusCode::ShapeMismatch,
                             "activation data size does not match shape");
    }
    if (a.row_scales.size() != static_cast<size_t>(m)) {
        return Status::error(StatusCode::ShapeMismatch,
                             "activation row scale count does not match rows");
    }
    if (m > 0 && k > 0 && a.data.empty()) {
        return Status::error(StatusCode::InvalidArgument,
                             "quantized activation data is empty");
    }
    for (int64_t r = 0; r < m; ++r) {
        const float sc = a.row_scales[static_cast<size_t>(r)];
        if (!(sc > 0.0f) || !std::isfinite(sc)) {
            return Status::error(StatusCode::Numerical,
                                 "activation row scale must be positive finite");
        }
    }
    if (opts.transpose_b) {
        if (b.rows != n || b.cols != k) {
            return Status::error(StatusCode::ShapeMismatch,
                                 "B shape must be [N,K] for transpose_b");
        }
    } else if (b.rows != k || b.cols != n) {
        return Status::error(StatusCode::ShapeMismatch,
                             "B shape must be [K,N] when transpose_b is false");
    }
    int64_t tasks = 0;
    if (!checked_mul_i64(m, n, tasks)) {
        return Status::error(StatusCode::Overflow, "output element count overflow");
    }
    if (tasks > 0 && out == nullptr) {
        return Status::error(StatusCode::InvalidArgument, "null output");
    }
    DecodedWeights dw;
    Status s = decode_weights(b, dw);
    if (!s.ok()) return s;
    if (tasks == 0) return Status::success();

    const uint8_t bits = code_bits_of(b.spec);
    const int64_t seq_stride = dw.layout.row_payload_stride;
    const CodecSpec spec = b.spec;
    const auto& layout = dw.layout;
    const float* scales = dw.scales.data();
    const int32_t* zps = dw.zero_points.data();
    const bool fast_seq_transpose =
        opts.transpose_b && k > 0 && b.layout == WeightLayout::Sequential;
    const int64_t cols_out = n;
    const float* bias_ptr = bias;
    const ActivationKind act = opts.activation;

    parallel_ranges(tasks, opts.num_threads,
                    [&](int64_t lo, int64_t hi, int) {
                        for (int64_t task = lo; task < hi; ++task) {
                            const int64_t row = task / cols_out;
                            const int64_t out_col = task % cols_out;
                            const int8_t* a_row = (k > 0)
                                                      ? (a.data.data() + row * k)
                                                      : nullptr;
                            const float a_scale =
                                a.row_scales[static_cast<size_t>(row)];
                            double acc = 0.0;
                            bool fast_done = false;
                            if (fast_seq_transpose) {
                                const uint8_t* b_row =
                                    b.payload + static_cast<size_t>(out_col) *
                                                    static_cast<size_t>(seq_stride);
                                switch (bits) {
                                    case 2:
                                        acc = dot_row_int8_transpose_seq<2>(
                                            a_row, b_row, out_col, k, spec,
                                            layout, scales, zps);
                                        fast_done = true;
                                        break;
                                    case 3:
                                        acc = dot_row_int8_transpose_seq<3>(
                                            a_row, b_row, out_col, k, spec,
                                            layout, scales, zps);
                                        fast_done = true;
                                        break;
                                    case 4:
                                        acc = dot_row_int8_transpose_seq<4>(
                                            a_row, b_row, out_col, k, spec,
                                            layout, scales, zps);
                                        fast_done = true;
                                        break;
                                    case 5:
                                        acc = dot_row_int8_transpose_seq<5>(
                                            a_row, b_row, out_col, k, spec,
                                            layout, scales, zps);
                                        fast_done = true;
                                        break;
                                    case 6:
                                        acc = dot_row_int8_transpose_seq<6>(
                                            a_row, b_row, out_col, k, spec,
                                            layout, scales, zps);
                                        fast_done = true;
                                        break;
                                    case 8:
                                        acc = dot_row_int8_transpose_seq<8>(
                                            a_row, b_row, out_col, k, spec,
                                            layout, scales, zps);
                                        fast_done = true;
                                        break;
                                    default:
                                        break;
                                }
                            }
                            if (!fast_done) {
                                acc = dot_int8_generic(
                                    a_row, k, b, opts.transpose_b, out_col, bits,
                                    seq_stride, spec, layout, scales, zps);
                            }
                            float value = static_cast<float>(acc * static_cast<double>(a_scale));
                            if (bias_ptr != nullptr) value += bias_ptr[out_col];
                            out[task] = apply_activation_scalar(value, act);
                        }
                    });
    return Status::success();
}

Status quant_linear_int8_activation_f32(const QuantizedActivation& a,
                                        const QuantizedMatrixRef& weight,
                                        int64_t out_dim, const float* bias,
                                        float* out, ActivationKind activation,
                                        int num_threads) {
    if (out_dim < 0) {
        return Status::error(StatusCode::InvalidArgument, "negative out_dim");
    }
    if (weight.rows != out_dim || weight.cols != a.cols) {
        return Status::error(StatusCode::ShapeMismatch,
                             "linear weight must be [out_dim, in_dim]");
    }
    QuantMatMulOptions opts;
    opts.transpose_b = true;
    opts.num_threads = num_threads;
    opts.activation = activation;
    return quant_matmul_int8_activation_f32(a, weight, out_dim, bias, out, opts);
}

}  // namespace quant
}  // namespace qwan
