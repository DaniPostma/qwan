// QWAN runtime dense kernels: int8 / int4 quantized dense matmul.
#include "quant_dense.hpp"

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <limits>
#include <thread>
#include <vector>

namespace qwan {
namespace dense {
namespace {

inline int resolve_threads(int num_threads, int64_t tasks) {
    if (tasks <= 1) return 1;
    int nt = num_threads;
    if (nt <= 0) {
        unsigned hc = std::thread::hardware_concurrency();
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

inline bool leading_product_checked(const Shape& shape, int64_t& out) {
    int64_t p = 1;
    if (shape.empty()) {
        out = 0;
        return true;
    }
    for (size_t i = 0; i + 1 < shape.size(); ++i) {
        if (shape[i] < 0) return false;
        if (shape[i] == 0) {
            p = 0;
            continue;
        }
        if (p != 0 &&
            p > std::numeric_limits<int64_t>::max() / shape[i]) {
            return false;
        }
        p *= shape[i];
    }
    out = p;
    return true;
}

inline int64_t leading_offset_row(int64_t flat, const Shape& shape,
                                  const Strides& strides) {
    int64_t off = 0;
    const int64_t rank = static_cast<int64_t>(shape.size());
    for (int64_t d = rank - 2; d >= 0; --d) {
        const int64_t dim = shape[static_cast<size_t>(d)];
        if (dim <= 0) continue;
        const int64_t idx = flat % dim;
        flat /= dim;
        off += idx * strides[static_cast<size_t>(d)];
    }
    return off;
}

inline size_t quant_index(const QuantMatrix& m, int64_t r, int64_t c) {
    switch (m.granularity) {
        case QuantGranularity::PerTensor:
            return 0;
        case QuantGranularity::PerRow:
            return static_cast<size_t>(r);
        case QuantGranularity::PerColumn:
            return static_cast<size_t>(c);
    }
    return 0;
}

inline int32_t raw_int8(const QuantMatrix& m, int64_t r, int64_t c) {
    const int8_t* p = static_cast<const int8_t*>(m.data);
    return static_cast<int32_t>(p[r * m.cols + c]);
}

inline int32_t raw_int4(const QuantMatrix& m, int64_t r, int64_t c) {
    const int64_t row_bytes = (m.cols + 1) / 2;
    const uint8_t* p = static_cast<const uint8_t*>(m.data);
    const uint8_t byte =
        p[r * row_bytes + (c >> 1)];
    return static_cast<int32_t>(
        unpack_signed_int4(byte, static_cast<int>(c & 1)));
}

inline int32_t raw_at_rowmajor(const QuantMatrix& m, int64_t r, int64_t c) {
    return m.format == QuantFormat::Int8 ? raw_int8(m, r, c)
                                         : raw_int4(m, r, c);
}

// Quantized 2D GEMM slice with f32 accumulators and on-the-fly weight decode.
void quant_gemm_slice(const float* a, int64_t a_row, int64_t a_col, int64_t M,
                      int64_t K, const QuantMatrix& b, bool trans_b,
                      const float* bias, float* c, int64_t c_row,
                      int64_t c_col, int64_t N, Activation act,
                      int num_threads) {
    if (M <= 0 || N <= 0) return;
    constexpr int64_t BM = 32;
    constexpr int64_t BN = 64;
    constexpr int64_t BK = 64;
    const int64_t row_blocks = (M + BM - 1) / BM;

    parallel_ranges(row_blocks, num_threads,
                    [&](int64_t t_lo, int64_t t_hi, int) {
        std::vector<float> pack_b;
        for (int64_t task = t_lo; task < t_hi; ++task) {
            const int64_t i0 = task * BM;
            const int64_t i1 = std::min(M, i0 + BM);
            const int64_t rows = i1 - i0;

            // Zero assigned output rows first.
            for (int64_t ii = 0; ii < rows; ++ii) {
                float* crow = c + (i0 + ii) * c_row;
                for (int64_t n = 0; n < N; ++n) {
                    crow[n * c_col] = 0.0f;
                }
            }

            if (K > 0) {
                for (int64_t j0 = 0; j0 < N; j0 += BN) {
                    const int64_t jlen = std::min(BN, N - j0);
                    for (int64_t k0 = 0; k0 < K; k0 += BK) {
                        const int64_t klen = std::min(BK, K - k0);
                        pack_b.resize(static_cast<size_t>(klen * jlen));
                        for (int64_t kk = 0; kk < klen; ++kk) {
                            float* dst = pack_b.data() + kk * jlen;
                            for (int64_t jj = 0; jj < jlen; ++jj) {
                                int64_t sr, sc;
                                if (trans_b) {
                                    sr = j0 + jj;
                                    sc = k0 + kk;
                                } else {
                                    sr = k0 + kk;
                                    sc = j0 + jj;
                                }
                                dst[jj] = quant_matrix_value(b, sr, sc);
                            }
                        }

                        for (int64_t ii = 0; ii < rows; ++ii) {
                            const float* arow =
                                a + (i0 + ii) * a_row + k0 * a_col;
                            float* crow =
                                c + (i0 + ii) * c_row + j0 * c_col;
                            for (int64_t kk = 0; kk < klen; ++kk) {
                                const float av = arow[kk * a_col];
                                if (av == 0.0f) continue;
                                const float* brow =
                                    pack_b.data() + kk * jlen;
                                for (int64_t jj = 0; jj < jlen; ++jj) {
                                    crow[jj * c_col] += av * brow[jj];
                                }
                            }
                        }
                    }
                }
            }

            // Fused bias + activation epilogue.
            for (int64_t ii = 0; ii < rows; ++ii) {
                float* crow = c + (i0 + ii) * c_row;
                for (int64_t n = 0; n < N; ++n) {
                    float* cp = crow + n * c_col;
                    float v = *cp;
                    if (bias != nullptr) v += bias[n];
                    *cp = activation_forward(v, act);
                }
            }
        }
    });
}

}  // namespace

size_t quant_scale_count(const QuantMatrix& m) {
    switch (m.granularity) {
        case QuantGranularity::PerTensor:
            return 1;
        case QuantGranularity::PerRow:
            return static_cast<size_t>(m.rows > 0 ? m.rows : 0);
        case QuantGranularity::PerColumn:
            return static_cast<size_t>(m.cols > 0 ? m.cols : 0);
    }
    return 0;
}

Status validate_quant_matrix(const QuantMatrix& m, std::string* error) {
    auto fail = [&](const std::string& msg) {
        if (error != nullptr) *error = msg;
        return Status::error(StatusCode::InvalidArgument, msg);
    };
    if (m.rows < 0 || m.cols < 0) {
        return fail("quant_matrix: negative dimension");
    }
    if (m.rows == 0 || m.cols == 0) {
        if (error != nullptr) error->clear();
        return Status::success();
    }
    if (m.rows > std::numeric_limits<int64_t>::max() / m.cols) {
        return fail("quant_matrix: shape overflow");
    }
    if (m.data == nullptr) {
        return fail("quant_matrix: null data pointer");
    }
    if (m.scales == nullptr) {
        return fail("quant_matrix: scales pointer is required");
    }
    if (m.format == QuantFormat::Int4 &&
        m.rows > std::numeric_limits<int64_t>::max() /
                     ((m.cols + 1) / 2)) {
        return fail("quant_matrix: int4 byte span overflow");
    }
    if (error != nullptr) error->clear();
    return Status::success();
}

int32_t quant_raw_value(const QuantMatrix& m, int64_t r, int64_t c) {
    return raw_at_rowmajor(m, r, c);
}

float quant_matrix_value(const QuantMatrix& m, int64_t r, int64_t c) {
    const size_t idx = quant_index(m, r, c);
    const float scale = m.scales != nullptr ? m.scales[idx] : 1.0f;
    const float zp = m.zero_points != nullptr ? m.zero_points[idx] : 0.0f;
    return (static_cast<float>(raw_at_rowmajor(m, r, c)) - zp) * scale;
}

Status dequantize_matrix(const QuantMatrix& m, const TensorView& out,
                         int num_threads) {
    std::string err;
    Status st = validate_quant_matrix(m, &err);
    if (!st.ok()) return st;
    st = check_view(out, "dequantize_matrix.out");
    if (!st.ok()) return st;
    if (out.dtype != DType::F32 || out.rank() != 2 ||
        out.shape[0] != m.rows || out.shape[1] != m.cols) {
        return Status::error(StatusCode::ShapeMismatch,
                             "dequantize_matrix: out must be f32 [rows, cols]");
    }
    if (m.rows == 0 || m.cols == 0) return Status::success();
    float* op = out.data_as<float>();
    const int64_t row_stride = out.strides[0];
    const int64_t col_stride = out.strides[1];
    parallel_ranges(m.rows, num_threads,
                    [&](int64_t lo, int64_t hi, int) {
        for (int64_t r = lo; r < hi; ++r) {
            float* row = op + r * row_stride;
            for (int64_t c = 0; c < m.cols; ++c) {
                row[c * col_stride] = quant_matrix_value(m, r, c);
            }
        }
    });
    return Status::success();
}

Status quant_matmul_f32(const ConstTensorView& a, const QuantMatrix& b,
                        const float* bias, const TensorView& c,
                        const QuantMatMulOptions& opts) {
    std::string err;
    Status st = validate_quant_matrix(b, &err);
    if (!st.ok()) return st;
    st = check_view(a, "quant_matmul_f32.a");
    if (!st.ok()) return st;
    st = check_view(c, "quant_matmul_f32.c");
    if (!st.ok()) return st;
    if (a.dtype != DType::F32) {
        return Status::error(StatusCode::DTypeMismatch,
                             "quant_matmul_f32: A must be f32");
    }
    if (c.dtype != DType::F32) {
        return Status::error(StatusCode::DTypeMismatch,
                             "quant_matmul_f32: C must be f32");
    }
    const int64_t ar = a.rank();
    if (ar < 2 || c.rank() != ar) {
        return Status::error(StatusCode::InvalidArgument,
                             "quant_matmul_f32: A/C must have rank >= 2 and equal rank");
    }
    const int64_t M = a.shape[static_cast<size_t>(ar - 2)];
    const int64_t K = a.shape[static_cast<size_t>(ar - 1)];
    int64_t N = 0;
    if (opts.transpose_b) {
        if (b.cols != K) {
            return Status::error(StatusCode::ShapeMismatch,
                                 "quant_matmul_f32: B cols must equal K");
        }
        N = b.rows;
    } else {
        if (b.rows != K) {
            return Status::error(StatusCode::ShapeMismatch,
                                 "quant_matmul_f32: B rows must equal K");
        }
        N = b.cols;
    }
    if (c.shape[static_cast<size_t>(ar - 2)] != M ||
        c.shape[static_cast<size_t>(ar - 1)] != N) {
        return Status::error(StatusCode::ShapeMismatch,
                             "quant_matmul_f32: C matrix shape mismatch");
    }
    for (int64_t d = 0; d + 2 < ar; ++d) {
        if (c.shape[static_cast<size_t>(d)] !=
            a.shape[static_cast<size_t>(d)]) {
            return Status::error(StatusCode::ShapeMismatch,
                                 "quant_matmul_f32: C leading shape mismatch");
        }
    }

    const Shape lead_shape(a.shape.begin(), a.shape.end() - 2);
    const Strides a_lead_strides(a.strides.begin(), a.strides.end() - 2);
    const Strides c_lead_strides(c.strides.begin(), c.strides.end() - 2);
    int64_t batches = 1;
    for (int64_t d : lead_shape) {
        if (d == 0) {
            batches = 0;
            break;
        }
        if (d > 0 &&
            batches > std::numeric_limits<int64_t>::max() / d) {
            return Status::error(StatusCode::InvalidArgument,
                                 "quant_matmul_f32: batch overflow");
        }
        batches *= d > 0 ? d : 1;
    }
    if (batches == 0 || M == 0 || N == 0) return Status::success();

    const int64_t a_row = a.strides[static_cast<size_t>(ar - 2)];
    const int64_t a_col = a.strides[static_cast<size_t>(ar - 1)];
    const int64_t c_row = c.strides[static_cast<size_t>(ar - 2)];
    const int64_t c_col = c.strides[static_cast<size_t>(ar - 1)];
    const float* a_ptr = a.data_as<float>();
    float* c_ptr = c.data_as<float>();

    for (int64_t bidx = 0; bidx < batches; ++bidx) {
        const int64_t aoff = unravel_offset(bidx, lead_shape, a_lead_strides);
        const int64_t coff = unravel_offset(bidx, lead_shape, c_lead_strides);
        quant_gemm_slice(a_ptr + aoff, a_row, a_col, M, K, b,
                         opts.transpose_b, bias, c_ptr + coff, c_row, c_col,
                         N, opts.activation, opts.num_threads);
    }
    return Status::success();
}

Status quant_linear_forward(const ConstTensorView& x,
                            const QuantMatrix& weight, const float* bias,
                            const TensorView& out, Activation activation,
                            int num_threads) {
    Status st = validate_quant_matrix(weight);
    if (!st.ok()) return st;
    st = check_view(x, "quant_linear_forward.x");
    if (!st.ok()) return st;
    st = check_view(out, "quant_linear_forward.out");
    if (!st.ok()) return st;
    if (x.dtype != DType::F32 || out.dtype != DType::F32) {
        return Status::error(StatusCode::DTypeMismatch,
                             "quant_linear_forward: x/out must be f32");
    }
    if (x.rank() < 1 || out.rank() != x.rank()) {
        return Status::error(StatusCode::InvalidArgument,
                             "quant_linear_forward: x/out rank mismatch");
    }
    const int64_t K = weight.cols;
    const int64_t N = weight.rows;
    if (x.shape.back() != K) {
        return Status::error(StatusCode::ShapeMismatch,
                             "quant_linear_forward: x last dim must equal weight cols");
    }
    for (size_t i = 0; i + 1 < x.shape.size(); ++i) {
        if (out.shape[i] != x.shape[i]) {
            return Status::error(StatusCode::ShapeMismatch,
                                 "quant_linear_forward: out leading shape mismatch");
        }
    }
    if (out.shape.back() != N) {
        return Status::error(StatusCode::ShapeMismatch,
                             "quant_linear_forward: out last dim must equal weight rows");
    }
    QuantMatMulOptions opts;
    opts.transpose_b = true;
    opts.num_threads = num_threads;
    opts.activation = activation;
    if (x.rank() == 1) {
        const ConstTensorView x2 =
            make_f32_view(x.data_as<float>(), {1, K}, {0, x.strides[0]});
        const TensorView out2 =
            make_f32_view(out.data_as<float>(), {1, N}, {0, out.strides[0]});
        return quant_matmul_f32(x2, weight, bias, out2, opts);
    }
    return quant_matmul_f32(x, weight, bias, out, opts);
}

Status validate_quantized_activation(const QuantizedActivation& a,
                                     std::string* error) {
    auto fail = [&](const std::string& msg) {
        if (error != nullptr) *error = msg;
        return Status::error(StatusCode::InvalidArgument, msg);
    };
    if (a.rows < 0 || a.cols < 0) {
        return fail("quant_activation: negative dimension");
    }
    if (a.rows == 0 || a.cols == 0) {
        if (error != nullptr) error->clear();
        return Status::success();
    }
    if (a.data == nullptr) {
        return fail("quant_activation: null data pointer");
    }
    if (a.row_scales == nullptr) {
        return fail("quant_activation: row_scales pointer is required");
    }
    const int64_t stride = a.row_stride != 0 ? a.row_stride : a.cols;
    if (stride < a.cols) {
        return fail("quant_activation: row_stride smaller than cols");
    }
    if (a.rows > std::numeric_limits<int64_t>::max() / stride) {
        return fail("quant_activation: byte span overflow");
    }
    if (error != nullptr) error->clear();
    return Status::success();
}

Status quantize_activation_int8(const ConstTensorView& x,
                                const TensorView& q_out,
                                const TensorView& scales_out) {
    Status st = check_view(x, "quantize_activation_int8.x");
    if (!st.ok()) return st;
    if (x.dtype != DType::F32 || x.rank() < 1) {
        return Status::error(StatusCode::InvalidArgument,
                             "quantize_activation_int8: x must be f32 rank >= 1");
    }
    st = check_view(q_out, "quantize_activation_int8.q_out");
    if (!st.ok()) return st;
    if (q_out.dtype != DType::I8 || q_out.shape != x.shape ||
        !is_contiguous(q_out)) {
        return Status::error(StatusCode::InvalidArgument,
                             "quantize_activation_int8: q_out must be contiguous i8 with x shape");
    }
    st = check_view(scales_out, "quantize_activation_int8.scales_out");
    if (!st.ok()) return st;
    const int64_t cols = x.shape.back();
    int64_t rows = 0;
    if (!leading_product_checked(x.shape, rows)) {
        return Status::error(StatusCode::InvalidArgument,
                             "quantize_activation_int8: shape overflow");
    }
    if (scales_out.dtype != DType::F32 || scales_out.rank() != 1 ||
        scales_out.shape[0] != rows) {
        return Status::error(StatusCode::ShapeMismatch,
                             "quantize_activation_int8: scales_out must be f32 [rows]");
    }
    if (rows == 0) return Status::success();
    if (cols == 0) {
        float* sp = scales_out.data_as<float>();
        const int64_t s_stride = scales_out.strides[0];
        for (int64_t m = 0; m < rows; ++m) sp[m * s_stride] = 1.0f;
        return Status::success();
    }

    const float* xp = x.data_as<float>();
    const int64_t x_col = x.strides.back();
    int8_t* qp = q_out.data_as<int8_t>();
    float* sp = scales_out.data_as<float>();
    const int64_t s_stride = scales_out.strides[0];
    for (int64_t m = 0; m < rows; ++m) {
        const int64_t base = leading_offset_row(m, x.shape, x.strides);
        float max_abs = 0.0f;
        for (int64_t c = 0; c < cols; ++c) {
            const float v = std::fabs(xp[base + c * x_col]);
            if (v > max_abs) max_abs = v;
        }
        const float scale = max_abs > 0.0f ? max_abs / 127.0f : 1.0f;
        sp[m * s_stride] = scale;
        int8_t* qrow = qp + m * cols;
        for (int64_t c = 0; c < cols; ++c) {
            const float v = xp[base + c * x_col] / scale;
            long qi = std::lround(static_cast<double>(v));
            if (qi > 127) qi = 127;
            if (qi < -127) qi = -127;
            qrow[c] = static_cast<int8_t>(qi);
        }
    }
    return Status::success();
}

Status quant_matmul_int8_f32(const QuantizedActivation& a,
                             const QuantMatrix& b, const float* bias,
                             const TensorView& out,
                             const QuantMatMulOptions& opts) {
    std::string err;
    Status st = validate_quantized_activation(a, &err);
    if (!st.ok()) return st;
    st = validate_quant_matrix(b, &err);
    if (!st.ok()) return st;
    st = check_view(out, "quant_matmul_int8_f32.out");
    if (!st.ok()) return st;
    if (out.dtype != DType::F32 || out.rank() != 2) {
        return Status::error(StatusCode::InvalidArgument,
                             "quant_matmul_int8_f32: out must be f32 rank 2");
    }
    const int64_t M = a.rows;
    const int64_t K = a.cols;
    int64_t N = 0;
    if (opts.transpose_b) {
        if (b.cols != K) {
            return Status::error(StatusCode::ShapeMismatch,
                                 "quant_matmul_int8_f32: B cols must equal K");
        }
        N = b.rows;
    } else {
        if (b.rows != K) {
            return Status::error(StatusCode::ShapeMismatch,
                                 "quant_matmul_int8_f32: B rows must equal K");
        }
        N = b.cols;
    }
    if (out.shape[0] != M || out.shape[1] != N) {
        return Status::error(StatusCode::ShapeMismatch,
                             "quant_matmul_int8_f32: out shape must be [M, N]");
    }
    if (M == 0 || N == 0) return Status::success();

    const int64_t a_stride = a.row_stride != 0 ? a.row_stride : a.cols;
    const int64_t c_row = out.strides[0];
    const int64_t c_col = out.strides[1];
    float* cp = out.data_as<float>();
    const Activation act = opts.activation;

    if (K == 0) {
        for (int64_t m = 0; m < M; ++m) {
            float* crow = cp + m * c_row;
            for (int64_t n = 0; n < N; ++n) {
                const float v = bias != nullptr ? bias[n] : 0.0f;
                crow[n * c_col] = activation_forward(v, act);
            }
        }
        return Status::success();
    }

    // Check whether each output channel's weight scale and zero point are
    // constant along the K reduction dimension.
    bool constant_over_k = false;
    if (b.granularity == QuantGranularity::PerTensor) {
        constant_over_k = true;
    } else if (opts.transpose_b) {
        constant_over_k = b.granularity == QuantGranularity::PerRow;
    } else {
        constant_over_k = b.granularity == QuantGranularity::PerColumn;
    }

    if (!constant_over_k) {
        // f32 dequant-on-the-fly fallback for granularities that vary along K.
        parallel_ranges(M, opts.num_threads,
                        [&](int64_t lo, int64_t hi, int) {
            for (int64_t m = lo; m < hi; ++m) {
                const int8_t* arow = a.data + m * a_stride;
                const float sx = a.row_scales[m];
                float* crow = cp + m * c_row;
                for (int64_t n = 0; n < N; ++n) {
                    float acc = 0.0f;
                    for (int64_t k = 0; k < K; ++k) {
                        const int64_t sr = opts.transpose_b ? n : k;
                        const int64_t sc = opts.transpose_b ? k : n;
                        const float wv = quant_matrix_value(b, sr, sc);
                        acc += (static_cast<float>(arow[k]) * sx) * wv;
                    }
                    float v = acc;
                    if (bias != nullptr) v += bias[n];
                    crow[n * c_col] = activation_forward(v, act);
                }
            }
        });
        return Status::success();
    }

    constexpr int64_t BM = 16;
    const int64_t row_blocks = (M + BM - 1) / BM;

    if (opts.transpose_b) {
        // B stored [N, K]; each output channel n has one scale/zero point.
        parallel_ranges(row_blocks, opts.num_threads,
                        [&](int64_t t_lo, int64_t t_hi, int) {
            for (int64_t task = t_lo; task < t_hi; ++task) {
                const int64_t i0 = task * BM;
                const int64_t i1 = std::min(M, i0 + BM);
                for (int64_t m = i0; m < i1; ++m) {
                    const int8_t* arow = a.data + m * a_stride;
                    const float sx = a.row_scales[m];
                    int64_t sum_xq = 0;
                    for (int64_t k = 0; k < K; ++k) {
                        sum_xq += static_cast<int64_t>(arow[k]);
                    }
                    float* crow = cp + m * c_row;
                    for (int64_t n = 0; n < N; ++n) {
                        float sw, zw;
                        if (b.granularity == QuantGranularity::PerTensor) {
                            sw = b.scales[0];
                            zw = b.zero_points != nullptr ? b.zero_points[0]
                                                          : 0.0f;
                        } else {
                            sw = b.scales[static_cast<size_t>(n)];
                            zw = b.zero_points != nullptr
                                     ? b.zero_points[static_cast<size_t>(n)]
                                     : 0.0f;
                        }
                        int64_t dot = 0;
                        if (b.format == QuantFormat::Int8) {
                            const int8_t* wrow =
                                static_cast<const int8_t*>(b.data) +
                                n * b.cols;
                            for (int64_t k = 0; k < K; ++k) {
                                dot += static_cast<int64_t>(arow[k]) *
                                       static_cast<int64_t>(wrow[k]);
                            }
                        } else {
                            const int64_t row_bytes = (b.cols + 1) / 2;
                            const uint8_t* wrow =
                                static_cast<const uint8_t*>(b.data) +
                                n * row_bytes;
                            int64_t k = 0;
                            for (; k + 1 < K; k += 2) {
                                const uint8_t byte = wrow[k >> 1];
                                const int32_t q0 =
                                    unpack_signed_int4(byte, 0);
                                const int32_t q1 =
                                    unpack_signed_int4(byte, 1);
                                dot += static_cast<int64_t>(arow[k]) * q0 +
                                       static_cast<int64_t>(arow[k + 1]) *
                                           q1;
                            }
                            if (k < K) {
                                const uint8_t byte = wrow[k >> 1];
                                dot += static_cast<int64_t>(arow[k]) *
                                       unpack_signed_int4(byte, 0);
                            }
                        }
                        const float acc =
                            sx * sw *
                            static_cast<float>(dot - static_cast<int64_t>(zw) *
                                                         sum_xq);
                        float v = acc;
                        if (bias != nullptr) v += bias[n];
                        crow[n * c_col] = activation_forward(v, act);
                    }
                }
            }
        });
        return Status::success();
    }

    // B stored [K, N]; granularity is PerTensor or PerColumn.
    parallel_ranges(row_blocks, opts.num_threads,
                    [&](int64_t t_lo, int64_t t_hi, int) {
        std::vector<int64_t> acc(static_cast<size_t>(N), 0);
        for (int64_t task = t_lo; task < t_hi; ++task) {
            const int64_t i0 = task * BM;
            const int64_t i1 = std::min(M, i0 + BM);
            for (int64_t m = i0; m < i1; ++m) {
                const int8_t* arow = a.data + m * a_stride;
                const float sx = a.row_scales[m];
                std::fill(acc.begin(), acc.end(), int64_t(0));
                int64_t sum_xq = 0;
                for (int64_t k = 0; k < K; ++k) {
                    const int64_t xq = static_cast<int64_t>(arow[k]);
                    sum_xq += xq;
                    if (xq == 0) continue;
                    if (b.format == QuantFormat::Int8) {
                        const int8_t* wrow =
                            static_cast<const int8_t*>(b.data) +
                            k * b.cols;
                        for (int64_t n = 0; n < N; ++n) {
                            acc[static_cast<size_t>(n)] +=
                                xq * static_cast<int64_t>(wrow[n]);
                        }
                    } else {
                        const int64_t row_bytes = (b.cols + 1) / 2;
                        const uint8_t* wrow =
                            static_cast<const uint8_t*>(b.data) +
                            k * row_bytes;
                        int64_t n = 0;
                        for (; n + 1 < N; n += 2) {
                            const uint8_t byte = wrow[n >> 1];
                            const int32_t q0 = unpack_signed_int4(byte, 0);
                            const int32_t q1 = unpack_signed_int4(byte, 1);
                            acc[static_cast<size_t>(n)] += xq * q0;
                            acc[static_cast<size_t>(n + 1)] += xq * q1;
                        }
                        if (n < N) {
                            const uint8_t byte = wrow[n >> 1];
                            acc[static_cast<size_t>(n)] +=
                                xq * unpack_signed_int4(byte, 0);
                        }
                    }
                }
                float* crow = cp + m * c_row;
                for (int64_t n = 0; n < N; ++n) {
                    float sw, zw;
                    if (b.granularity == QuantGranularity::PerTensor) {
                        sw = b.scales[0];
                        zw = b.zero_points != nullptr ? b.zero_points[0]
                                                      : 0.0f;
                    } else {
                        sw = b.scales[static_cast<size_t>(n)];
                        zw = b.zero_points != nullptr
                                 ? b.zero_points[static_cast<size_t>(n)]
                                 : 0.0f;
                    }
                    const float deq =
                        sx * sw *
                        static_cast<float>(
                            acc[static_cast<size_t>(n)] -
                            static_cast<int64_t>(zw) * sum_xq);
                    float v = deq;
                    if (bias != nullptr) v += bias[n];
                    crow[n * c_col] = activation_forward(v, act);
                }
            }
        }
    });
    return Status::success();
}

}  // namespace dense
}  // namespace qwan
