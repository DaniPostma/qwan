// QWAN runtime dense kernels: f32 GEMM / GEMV implementation.
#include "matmul.hpp"

#include <algorithm>
#include <cmath>
#include <cstdint>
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

// Runs fn(lo, hi, thread_index) across contiguous ranges of [0, count).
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
    const int64_t hi0 = count / nt;
    fn(int64_t(0), hi0, 0);
    for (auto& th : threads) th.join();
}

Strides broadcast_batch_strides(const Strides& batch_strides,
                                const Shape& batch_shape, const Shape& target) {
    Strides out(target.size(), 0);
    const size_t shift = target.size() - batch_shape.size();
    for (size_t i = 0; i < batch_shape.size(); ++i) {
        const size_t ti = i + shift;
        if (batch_shape[i] == 1 && target[ti] != 1) {
            out[ti] = 0;
        } else {
            out[ti] = batch_strides[i];
        }
    }
    return out;
}

int64_t batch_offset(int64_t flat, const Shape& batch_shape,
                     const Strides& expanded) {
    int64_t off = 0;
    for (size_t d = batch_shape.size(); d-- > 0;) {
        const int64_t dim = batch_shape[d];
        const int64_t idx = dim > 0 ? flat % dim : 0;
        flat = dim > 0 ? flat / dim : 0;
        off += idx * expanded[d];
    }
    return off;
}

Status validate_f32_views(const ConstTensorView& a, const ConstTensorView& b,
                          const TensorView& c) {
    Status st = check_view(a, "gemm.A");
    if (!st.ok()) return st;
    st = check_view(b, "gemm.B");
    if (!st.ok()) return st;
    st = check_view(c, "gemm.C");
    if (!st.ok()) return st;
    if (a.dtype != DType::F32)
        return Status::error(StatusCode::DTypeMismatch,
                             "gemm: A must be f32");
    if (b.dtype != DType::F32)
        return Status::error(StatusCode::DTypeMismatch,
                             "gemm: B must be f32");
    if (c.dtype != DType::F32)
        return Status::error(StatusCode::DTypeMismatch,
                             "gemm: C must be f32");
    return Status::success();
}

}  // namespace

Status gemm(const ConstTensorView& a, const ConstTensorView& b,
            const TensorView& c, const GemmOptions& opts) {
    Status st = validate_f32_views(a, b, c);
    if (!st.ok()) return st;

    const int64_t ar = a.rank();
    const int64_t br = b.rank();
    if (ar < 2 || br < 2) {
        return Status::error(StatusCode::InvalidArgument,
                             "gemm: A and B must have rank >= 2");
    }

    // Derive logical [..., M, K] for op(A) and [..., K, N] for op(B).
    int64_t M = 0, K = 0, N = 0, a_m_stride = 0, a_k_stride = 0;
    if (!opts.transpose_a) {
        M = a.shape[static_cast<size_t>(ar - 2)];
        K = a.shape[static_cast<size_t>(ar - 1)];
        a_m_stride = a.strides[static_cast<size_t>(ar - 2)];
        a_k_stride = a.strides[static_cast<size_t>(ar - 1)];
    } else {
        K = a.shape[static_cast<size_t>(ar - 2)];
        M = a.shape[static_cast<size_t>(ar - 1)];
        a_k_stride = a.strides[static_cast<size_t>(ar - 2)];
        a_m_stride = a.strides[static_cast<size_t>(ar - 1)];
    }

    int64_t b_k_stride = 0, b_n_stride = 0, B_K = 0;
    if (!opts.transpose_b) {
        B_K = b.shape[static_cast<size_t>(br - 2)];
        N = b.shape[static_cast<size_t>(br - 1)];
        b_k_stride = b.strides[static_cast<size_t>(br - 2)];
        b_n_stride = b.strides[static_cast<size_t>(br - 1)];
    } else {
        N = b.shape[static_cast<size_t>(br - 2)];
        B_K = b.shape[static_cast<size_t>(br - 1)];
        b_n_stride = b.strides[static_cast<size_t>(br - 2)];
        b_k_stride = b.strides[static_cast<size_t>(br - 1)];
    }
    if (K != B_K) {
        return Status::error(StatusCode::ShapeMismatch,
                             "gemm: inner dimensions K do not match");
    }

    const Shape a_batch(a.shape.begin(), a.shape.end() - 2);
    const Shape b_batch(b.shape.begin(), b.shape.end() - 2);
    Shape batch_shape;
    st = broadcast_shapes(a_batch, b_batch, batch_shape);
    if (!st.ok()) return st;

    // C must have shape batch_shape + [M, N].
    if (c.rank() != static_cast<int64_t>(batch_shape.size()) + 2) {
        return Status::error(StatusCode::ShapeMismatch,
                             "gemm: C rank mismatch");
    }
    for (size_t i = 0; i < batch_shape.size(); ++i) {
        if (c.shape[i] != batch_shape[i]) {
            return Status::error(StatusCode::ShapeMismatch,
                                 "gemm: C batch shape mismatch");
        }
    }
    if (c.shape[batch_shape.size()] != M ||
        c.shape[batch_shape.size() + 1] != N) {
        return Status::error(StatusCode::ShapeMismatch,
                             "gemm: C matrix shape mismatch");
    }

    const Strides a_batch_strides(a.strides.begin(), a.strides.end() - 2);
    const Strides b_batch_strides(b.strides.begin(), b.strides.end() - 2);
    const Strides a_exp = broadcast_batch_strides(a_batch_strides, a_batch,
                                                 batch_shape);
    const Strides b_exp = broadcast_batch_strides(b_batch_strides, b_batch,
                                                 batch_shape);
    const Strides c_batch_strides(c.strides.begin(),
                                  c.strides.begin() +
                                      static_cast<int64_t>(batch_shape.size()));
    const int64_t c_m_stride =
        c.strides[batch_shape.size()];
    const int64_t c_n_stride =
        c.strides[batch_shape.size() + 1];

    int64_t batch_count = 1;
    if (!checked_numel(batch_shape, batch_count)) {
        return Status::error(StatusCode::InvalidArgument,
                             "gemm: batch size overflow");
    }
    if (batch_count == 0 || M == 0 || N == 0) {
        return Status::success();
    }

    const int64_t total_flops =
        M > 0 && N > 0 && K > 0 ? M * N * K : 0;
    const bool use_naive =
        !opts.allow_fast_path || total_flops <= 16384 || K <= 0;

    // Row blocking for task partitioning.
    constexpr int64_t BM_TILED = 32;
    constexpr int64_t BN_TILE = 64;
    constexpr int64_t BK_TILE = 64;
    const int64_t row_block = use_naive ? 64 : BM_TILED;
    const int64_t row_blocks = (M + row_block - 1) / row_block;
    const int64_t task_count = batch_count * row_blocks;

    const float* a_ptr = a.data_as<float>();
    const float* b_ptr = b.data_as<float>();
    float* c_ptr = c.data_as<float>();

    parallel_ranges(
        task_count, opts.num_threads,
        [&](int64_t t_lo, int64_t t_hi, int /*thread_index*/) {
            std::vector<float> pack_a;
            std::vector<float> pack_b;
            for (int64_t task = t_lo; task < t_hi; ++task) {
                const int64_t batch = task / row_blocks;
                const int64_t ib = task % row_blocks;
                const int64_t i0 = ib * row_block;
                const int64_t i1 = std::min(M, i0 + row_block);
                const int64_t rows = i1 - i0;

                const int64_t off_a =
                    batch_offset(batch, batch_shape, a_exp);
                const int64_t off_b =
                    batch_offset(batch, batch_shape, b_exp);
                const int64_t off_c =
                    batch_offset(batch, batch_shape, c_batch_strides);

                const float* a_base = a_ptr + off_a;
                const float* b_base = b_ptr + off_b;
                float* c_base = c_ptr + off_c;

                // Initialize assigned C rows: C = beta * C (or zero).
                for (int64_t i = i0; i < i1; ++i) {
                    float* crow = c_base + i * c_m_stride;
                    if (opts.beta == 0.0f) {
                        for (int64_t j = 0; j < N; ++j) {
                            crow[j * c_n_stride] = 0.0f;
                        }
                    } else {
                        for (int64_t j = 0; j < N; ++j) {
                            float* cp = crow + j * c_n_stride;
                            *cp = opts.beta * (*cp);
                        }
                    }
                }

                if (K == 0 || opts.alpha == 0.0f) continue;

                if (use_naive) {
                    for (int64_t i = i0; i < i1; ++i) {
                        const float* arow = a_base + i * a_m_stride;
                        float* crow = c_base + i * c_m_stride;
                        for (int64_t k = 0; k < K; ++k) {
                            const float av =
                                opts.alpha * arow[k * a_k_stride];
                            if (av == 0.0f) continue;
                            const float* brow = b_base + k * b_k_stride;
                            if (c_n_stride == 1) {
                                for (int64_t j = 0; j < N; ++j) {
                                    crow[j] += av * brow[j * b_n_stride];
                                }
                            } else {
                                for (int64_t j = 0; j < N; ++j) {
                                    crow[j * c_n_stride] +=
                                        av * brow[j * b_n_stride];
                                }
                            }
                        }
                    }
                    continue;
                }

                // Cache-blocked tiled path: pack A tile (rows x klen) with
                // alpha folded in and B tile (klen x jlen), then accumulate
                // using an outer-product micro loop.
                for (int64_t j0 = 0; j0 < N; j0 += BN_TILE) {
                    const int64_t jlen = std::min(BN_TILE, N - j0);
                    for (int64_t k0 = 0; k0 < K; k0 += BK_TILE) {
                        const int64_t klen = std::min(BK_TILE, K - k0);

                        pack_a.resize(static_cast<size_t>(rows * klen));
                        for (int64_t ii = 0; ii < rows; ++ii) {
                            const float* arow =
                                a_base + (i0 + ii) * a_m_stride;
                            float* dst =
                                pack_a.data() + ii * klen;
                            for (int64_t kk = 0; kk < klen; ++kk) {
                                dst[kk] =
                                    opts.alpha *
                                    arow[(k0 + kk) * a_k_stride];
                            }
                        }

                        pack_b.resize(static_cast<size_t>(klen * jlen));
                        for (int64_t kk = 0; kk < klen; ++kk) {
                            const float* brow =
                                b_base + (k0 + kk) * b_k_stride;
                            float* dst =
                                pack_b.data() + kk * jlen;
                            for (int64_t jj = 0; jj < jlen; ++jj) {
                                dst[jj] = brow[(j0 + jj) * b_n_stride];
                            }
                        }

                        for (int64_t ii = 0; ii < rows; ++ii) {
                            float* crow =
                                c_base + (i0 + ii) * c_m_stride +
                                j0 * c_n_stride;
                            const float* arow =
                                pack_a.data() + ii * klen;
                            if (c_n_stride == 1) {
                                for (int64_t kk = 0; kk < klen; ++kk) {
                                    const float av = arow[kk];
                                    if (av == 0.0f) continue;
                                    const float* brow =
                                        pack_b.data() + kk * jlen;
                                    for (int64_t jj = 0; jj < jlen; ++jj) {
                                        crow[jj] += av * brow[jj];
                                    }
                                }
                            } else {
                                for (int64_t kk = 0; kk < klen; ++kk) {
                                    const float av = arow[kk];
                                    if (av == 0.0f) continue;
                                    const float* brow =
                                        pack_b.data() + kk * jlen;
                                    for (int64_t jj = 0; jj < jlen; ++jj) {
                                        crow[jj * c_n_stride] +=
                                            av * brow[jj];
                                    }
                                }
                            }
                        }
                    }
                }
            }
        });

    return Status::success();
}

Status batched_gemm(const ConstTensorView& a, const ConstTensorView& b,
                    const TensorView& c, const GemmOptions& opts) {
    if (a.rank() < 3 || b.rank() < 3 || c.rank() < 3) {
        return Status::error(StatusCode::InvalidArgument,
                             "batched_gemm: expected rank >= 3 operands");
    }
    return gemm(a, b, c, opts);
}

Status gemv(const ConstTensorView& a, const ConstTensorView& x,
            const TensorView& y, float alpha, float beta, bool transpose_a,
            int num_threads) {
    Status st = check_view(a, "gemv.A");
    if (!st.ok()) return st;
    st = check_view(x, "gemv.x");
    if (!st.ok()) return st;
    st = check_view(y, "gemv.y");
    if (!st.ok()) return st;
    if (a.dtype != DType::F32 || x.dtype != DType::F32 ||
        y.dtype != DType::F32) {
        return Status::error(StatusCode::DTypeMismatch,
                             "gemv: all operands must be f32");
    }
    if (a.rank() != 2 || x.rank() != 1 || y.rank() != 1) {
        return Status::error(StatusCode::InvalidArgument,
                             "gemv: expected A [M,K], x [K], y [M]");
    }

    int64_t M = 0, K = 0, a_m_stride = 0, a_k_stride = 0;
    if (!transpose_a) {
        M = a.shape[0];
        K = a.shape[1];
        a_m_stride = a.strides[0];
        a_k_stride = a.strides[1];
    } else {
        K = a.shape[0];
        M = a.shape[1];
        a_k_stride = a.strides[0];
        a_m_stride = a.strides[1];
    }
    if (x.shape[0] != K) {
        return Status::error(StatusCode::ShapeMismatch,
                             "gemv: x length must equal K");
    }
    if (y.shape[0] != M) {
        return Status::error(StatusCode::ShapeMismatch,
                             "gemv: y length must equal M");
    }

    const float* a_ptr = a.data_as<float>();
    const float* x_ptr = x.data_as<float>();
    float* y_ptr = y.data_as<float>();
    const int64_t x_stride = x.strides[0];
    const int64_t y_stride = y.strides[0];

    parallel_ranges(
        M, num_threads, [&](int64_t lo, int64_t hi, int) {
            for (int64_t i = lo; i < hi; ++i) {
                float* yp = y_ptr + i * y_stride;
                float accum = 0.0f;
                if (K > 0 && alpha != 0.0f) {
                    const float* arow = a_ptr + i * a_m_stride;
                    for (int64_t k = 0; k < K; ++k) {
                        accum += arow[k * a_k_stride] * x_ptr[k * x_stride];
                    }
                }
                if (beta == 0.0f) {
                    *yp = alpha * accum;
                } else {
                    *yp = beta * (*yp) + alpha * accum;
                }
            }
        });
    return Status::success();
}

}  // namespace dense
}  // namespace qwan
