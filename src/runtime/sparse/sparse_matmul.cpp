// QWAN runtime sparsity/MoE: CSR and 2:4 structured sparse matmul kernels.
#include "sparse_matmul.hpp"

#include <algorithm>
#include <cmath>
#include <cstring>
#include <limits>

namespace qwan {
namespace sparse {

Status CsrMatrix::validate() const {
    if (rows < 0 || cols < 0) {
        return invalid_argument("CsrMatrix: negative shape");
    }
    if (row_ptr.size() != static_cast<size_t>(rows + 1)) {
        return invalid_argument("CsrMatrix: row_ptr size must be rows + 1");
    }
    if (col_indices.size() != values.size()) {
        return invalid_argument("CsrMatrix: col_indices/values size mismatch");
    }
    if (rows > 0 && row_ptr[0] != 0) {
        return invalid_argument("CsrMatrix: row_ptr[0] must be 0");
    }
    if (rows == 0) {
        if (!row_ptr.empty() && row_ptr[0] != 0) {
            return invalid_argument("CsrMatrix: row_ptr[0] must be 0");
        }
        if (!col_indices.empty()) {
            return invalid_argument("CsrMatrix: nonempty columns for empty matrix");
        }
        return Status::success();
    }
    int32_t prev = 0;
    for (int64_t r = 0; r <= rows; ++r) {
        const int32_t p = row_ptr[static_cast<size_t>(r)];
        if (p < 0 || static_cast<size_t>(p) > col_indices.size()) {
            return out_of_bounds("CsrMatrix: row_ptr out of range");
        }
        if (r > 0 && p < prev) {
            return invalid_argument("CsrMatrix: row_ptr must be non-decreasing");
        }
        prev = p;
    }
    if (static_cast<size_t>(row_ptr[static_cast<size_t>(rows)]) !=
        col_indices.size()) {
        return invalid_argument("CsrMatrix: row_ptr[rows] must equal nnz");
    }
    for (int64_t r = 0; r < rows; ++r) {
        const int32_t begin = row_ptr[static_cast<size_t>(r)];
        const int32_t end = row_ptr[static_cast<size_t>(r + 1)];
        int32_t last_col = -1;
        for (int32_t p = begin; p < end; ++p) {
            const int32_t c = col_indices[static_cast<size_t>(p)];
            if (c < 0 || c >= cols) {
                return out_of_bounds("CsrMatrix: column index out of range");
            }
            if (c <= last_col) {
                return invalid_argument(
                    "CsrMatrix: column indices must be strictly ascending");
            }
            last_col = c;
        }
    }
    return Status::success();
}

Status csr_from_dense(const ConstTensorView& dense, CsrMatrix& out,
                      float drop_tol) {
    Status s = check_f32_rank(dense, 2, "csr_from_dense.dense");
    if (!s.ok()) return s;
    if (!std::isfinite(drop_tol) || drop_tol < 0.0f) {
        return invalid_argument("csr_from_dense: invalid drop_tol");
    }
    const int64_t rows = dense.shape[0];
    const int64_t cols = dense.shape[1];
    if (rows > std::numeric_limits<int32_t>::max() ||
        cols > std::numeric_limits<int32_t>::max()) {
        return invalid_argument("csr_from_dense: dimensions exceed int32");
    }
    const float* data = dense.data_as<float>();
    CsrMatrix m;
    m.rows = rows;
    m.cols = cols;
    m.row_ptr.assign(static_cast<size_t>(rows + 1), 0);
    if (rows == 0 || cols == 0) {
        out = std::move(m);
        return Status::success();
    }
    int64_t nnz = 0;
    for (int64_t r = 0; r < rows; ++r) {
        for (int64_t c = 0; c < cols; ++c) {
            const int64_t off = r * dense.strides[0] + c * dense.strides[1];
            const float v = data[off];
            if (!std::isfinite(v)) {
                return invalid_argument("csr_from_dense: non-finite entry");
            }
            if (std::fabs(v) > drop_tol) {
                m.col_indices.push_back(static_cast<int32_t>(c));
                m.values.push_back(v);
                ++nnz;
                if (nnz > std::numeric_limits<int32_t>::max()) {
                    return invalid_argument("csr_from_dense: nnz exceeds int32");
                }
            }
        }
        m.row_ptr[static_cast<size_t>(r + 1)] =
            static_cast<int32_t>(nnz);
    }
    out = std::move(m);
    return Status::success();
}

Status spmv_csr(const CsrMatrix& a, const float* x, float* y,
                bool accumulate, float alpha) {
    Status s = a.validate();
    if (!s.ok()) return s;
    if (a.rows == 0 || a.cols == 0) return Status::success();
    if (x == nullptr || y == nullptr) {
        return invalid_argument("spmv_csr: null operand");
    }
    for (int64_t r = 0; r < a.rows; ++r) {
        const int32_t begin = a.row_ptr[static_cast<size_t>(r)];
        const int32_t end = a.row_ptr[static_cast<size_t>(r + 1)];
        double acc = 0.0;
        for (int32_t p = begin; p < end; ++p) {
            const int32_t c = a.col_indices[static_cast<size_t>(p)];
            acc += static_cast<double>(a.values[static_cast<size_t>(p)]) *
                   static_cast<double>(x[c]);
        }
        const float contrib = static_cast<float>(acc) * alpha;
        if (accumulate) {
            y[r] += contrib;
        } else {
            y[r] = contrib;
        }
    }
    return Status::success();
}

Status spmm_csr(const CsrMatrix& a, const float* x, int64_t columns, float* y,
                bool accumulate, float alpha) {
    Status s = a.validate();
    if (!s.ok()) return s;
    if (columns < 0) {
        return invalid_argument("spmm_csr: negative columns");
    }
    if (a.rows == 0 || columns == 0) return Status::success();
    if (x == nullptr || y == nullptr) {
        return invalid_argument("spmm_csr: null operand");
    }
    if (a.cols == 0) {
        if (!accumulate) {
            const int64_t n = a.rows * columns;
            for (int64_t i = 0; i < n; ++i) y[i] = 0.0f;
        }
        return Status::success();
    }
    for (int64_t r = 0; r < a.rows; ++r) {
        const int32_t begin = a.row_ptr[static_cast<size_t>(r)];
        const int32_t end = a.row_ptr[static_cast<size_t>(r + 1)];
        float* yrow = y + r * columns;
        if (!accumulate) {
            for (int64_t j = 0; j < columns; ++j) yrow[j] = 0.0f;
        }
        for (int32_t p = begin; p < end; ++p) {
            const int32_t c = a.col_indices[static_cast<size_t>(p)];
            const float v = a.values[static_cast<size_t>(p)] * alpha;
            const float* xrow = x + static_cast<int64_t>(c) * columns;
            for (int64_t j = 0; j < columns; ++j) {
                yrow[j] += v * xrow[j];
            }
        }
    }
    return Status::success();
}

Status Sparse24Matrix::validate() const {
    if (rows < 0 || cols < 0) {
        return invalid_argument("Sparse24Matrix: negative shape");
    }
    if (cols % 4 != 0) {
        return invalid_argument("Sparse24Matrix: cols must be divisible by 4");
    }
    const int64_t g = groups();
    if (rows > 0 && g > 0 &&
        static_cast<uint64_t>(rows) >
            static_cast<uint64_t>(std::numeric_limits<size_t>::max() /
                                  static_cast<uint64_t>(g) / 2u)) {
        return invalid_argument("Sparse24Matrix: shape overflow");
    }
    const size_t expected = static_cast<size_t>(rows) * static_cast<size_t>(g) * 2u;
    if (values.size() != expected || indices.size() != expected) {
        return invalid_argument("Sparse24Matrix: storage size mismatch");
    }
    for (int64_t r = 0; r < rows; ++r) {
        for (int64_t gg = 0; gg < g; ++gg) {
            const size_t base =
                (static_cast<size_t>(r) * static_cast<size_t>(g) +
                 static_cast<size_t>(gg)) *
                2u;
            const uint8_t i0 = indices[base];
            const uint8_t i1 = indices[base + 1];
            if (i0 >= 4 || i1 >= 4) {
                return out_of_bounds("Sparse24Matrix: index out of [0,4)");
            }
            if (i0 >= i1) {
                return invalid_argument("Sparse24Matrix: indices must ascend");
            }
        }
    }
    return Status::success();
}

Status sparse24_from_dense(const ConstTensorView& dense, Sparse24Matrix& out,
                           float drop_tol) {
    Status s = check_f32_rank(dense, 2, "sparse24_from_dense.dense");
    if (!s.ok()) return s;
    if (!std::isfinite(drop_tol) || drop_tol < 0.0f) {
        return invalid_argument("sparse24_from_dense: invalid drop_tol");
    }
    if (dense.shape[1] % 4 != 0) {
        return invalid_argument(
            "sparse24_from_dense: cols must be divisible by 4");
    }
    const int64_t rows = dense.shape[0];
    const int64_t cols = dense.shape[1];
    Sparse24Matrix m;
    m.rows = rows;
    m.cols = cols;
    const int64_t g = cols / 4;
    const size_t total = static_cast<size_t>(rows) * static_cast<size_t>(g) * 2u;
    m.values.assign(total, 0.0f);
    m.indices.assign(total, 0);
    const float* data = dense.data_as<float>();
    for (int64_t r = 0; r < rows; ++r) {
        for (int64_t gg = 0; gg < g; ++gg) {
            struct Candidate {
                float abs_v;
                float v;
                int idx;
            };
            Candidate cand[4];
            for (int j = 0; j < 4; ++j) {
                const int64_t c = gg * 4 + j;
                const int64_t off = r * dense.strides[0] + c * dense.strides[1];
                float v = data[off];
                if (!std::isfinite(v)) {
                    return invalid_argument(
                        "sparse24_from_dense: non-finite entry");
                }
                if (std::fabs(v) <= drop_tol) v = 0.0f;
                cand[j] = Candidate{std::fabs(v), v, j};
            }
            // Select two largest magnitudes; strict > keeps lower index on
            // ties. Stable insertion with deterministic scan.
            int best0 = -1;
            int best1 = -1;
            for (int j = 0; j < 4; ++j) {
                if (best0 < 0 || cand[j].abs_v > cand[best0].abs_v) {
                    best1 = best0;
                    best0 = j;
                } else if (best1 < 0 || cand[j].abs_v > cand[best1].abs_v) {
                    best1 = j;
                }
            }
            if (best1 < 0) best1 = (best0 == 0) ? 1 : 0;
            if (best0 < 0) best0 = 0;
            int first = best0 < best1 ? best0 : best1;
            int second = best0 < best1 ? best1 : best0;
            const size_t base =
                (static_cast<size_t>(r) * static_cast<size_t>(g) +
                 static_cast<size_t>(gg)) *
                2u;
            m.indices[base] = static_cast<uint8_t>(first);
            m.indices[base + 1] = static_cast<uint8_t>(second);
            m.values[base] = cand[first].v;
            m.values[base + 1] = cand[second].v;
        }
    }
    out = std::move(m);
    return Status::success();
}

Status spmm_24(const Sparse24Matrix& a, const float* x, int64_t columns,
               float* y, bool accumulate, float alpha) {
    Status s = a.validate();
    if (!s.ok()) return s;
    if (columns < 0) {
        return invalid_argument("spmm_24: negative columns");
    }
    if (a.rows == 0 || columns == 0) return Status::success();
    if (x == nullptr || y == nullptr) {
        return invalid_argument("spmm_24: null operand");
    }
    const int64_t g = a.groups();
    for (int64_t r = 0; r < a.rows; ++r) {
        float* yrow = y + r * columns;
        if (!accumulate) {
            for (int64_t j = 0; j < columns; ++j) yrow[j] = 0.0f;
        }
        for (int64_t gg = 0; gg < g; ++gg) {
            const size_t base =
                (static_cast<size_t>(r) * static_cast<size_t>(g) +
                 static_cast<size_t>(gg)) *
                2u;
            const int c0 = static_cast<int>(gg * 4) + a.indices[base];
            const int c1 = static_cast<int>(gg * 4) + a.indices[base + 1];
            const float v0 = a.values[base] * alpha;
            const float v1 = a.values[base + 1] * alpha;
            const float* x0 = x + static_cast<int64_t>(c0) * columns;
            const float* x1 = x + static_cast<int64_t>(c1) * columns;
            for (int64_t j = 0; j < columns; ++j) {
                yrow[j] += v0 * x0[j] + v1 * x1[j];
            }
        }
    }
    return Status::success();
}

Status spmv_24(const Sparse24Matrix& a, const float* x, float* y,
               bool accumulate, float alpha) {
    return spmm_24(a, x, 1, y, accumulate, alpha);
}

}  // namespace sparse
}  // namespace qwan
