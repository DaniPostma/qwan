// QWAN runtime sparsity/MoE: CSR and 2:4 structured sparse matmul kernels.
#pragma once

#include "types.hpp"

namespace qwan {
namespace sparse {

// Compressed sparse row f32 matrix. Each row's column indices are strictly
// ascending so accumulation order is deterministic.
struct CsrMatrix {
    int64_t rows = 0;
    int64_t cols = 0;
    std::vector<int32_t> row_ptr;     // rows + 1 entries
    std::vector<int32_t> col_indices; // nnz entries
    std::vector<float> values;        // nnz entries

    int64_t nnz() const {
        return static_cast<int64_t>(col_indices.size());
    }
    Status validate() const;
};

// Build CSR from a dense [rows, cols] f32 view with arbitrary strides. Entries
// with |v| <= drop_tol are omitted. Deterministic column ordering.
Status csr_from_dense(const ConstTensorView& dense, CsrMatrix& out,
                      float drop_tol = 0.0f);

// y[rows] = alpha * A * x [+ existing y if accumulate]. x/y are contiguous.
Status spmv_csr(const CsrMatrix& a, const float* x, float* y,
                bool accumulate = false, float alpha = 1.0f);

// Y[rows, columns] = alpha * A * X [+ existing Y if accumulate].
// X is row-major [cols, columns]; Y is row-major [rows, columns].
Status spmm_csr(const CsrMatrix& a, const float* x, int64_t columns, float* y,
                bool accumulate = false, float alpha = 1.0f);

// Structured 2:4 sparse f32 matrix. `cols` must be divisible by 4; each group
// of four columns stores exactly two values at two indices in [0, 4). Indices
// are stored ascending within each pair for deterministic ordering.
struct Sparse24Matrix {
    int64_t rows = 0;
    int64_t cols = 0;
    std::vector<float> values;    // rows * (cols / 4) * 2
    std::vector<uint8_t> indices; // rows * (cols / 4) * 2, each 0..3

    int64_t groups() const { return cols / 4; }
    int64_t nnz() const {
        return static_cast<int64_t>(values.size());
    }
    Status validate() const;
};

// Compress a dense [rows, cols] matrix into 2:4 form by keeping the two
// largest-magnitude entries per group of four. Ties break toward lower column
// indices; selected indices are emitted ascending. Missing slots (e.g. all
// zeros or drop_tol filtering) are stored as zero-valued pairs so that the
// representation always has two entries per group.
Status sparse24_from_dense(const ConstTensorView& dense, Sparse24Matrix& out,
                           float drop_tol = 0.0f);

// Y[rows, columns] = alpha * A24 * X [+ existing Y if accumulate].
// X is row-major [cols, columns]; Y is row-major [rows, columns].
Status spmm_24(const Sparse24Matrix& a, const float* x, int64_t columns,
               float* y, bool accumulate = false, float alpha = 1.0f);

// Vector form of spmm_24 (columns == 1).
Status spmv_24(const Sparse24Matrix& a, const float* x, float* y,
               bool accumulate = false, float alpha = 1.0f);

}  // namespace sparse
}  // namespace qwan
