// QWAN runtime sparsity/MoE: grouped GEMM dispatch across dense/CSR/2:4 paths.
#pragma once

#include "sparse_matmul.hpp"

namespace qwan {
namespace sparse {

enum class GemmBackend : uint8_t {
    Dense = 0,
    Csr = 1,
    Structured24 = 2,
};

// One independent C[m,n] = alpha * op(A)[m,k] * B[k,n] (+ C if accumulate).
// Dense backend uses A = task.a [m,k] and B = task.b [k,n] (row-major).
// Csr backend uses A = *task.csr_a [m,k] and B = task.b [k,n].
// Structured24 backend uses A = *task.s24_a [m,k] and B = task.b [k,n].
// C is always row-major [m,n]. Tasks are executed in array order and each
// output element's accumulation order is fixed, giving deterministic results.
struct GroupedGemmTask {
    GemmBackend backend = GemmBackend::Dense;
    int64_t m = 0;
    int64_t n = 0;
    int64_t k = 0;
    const float* a = nullptr;
    const float* b = nullptr;
    float* c = nullptr;
    const CsrMatrix* csr_a = nullptr;
    const Sparse24Matrix* s24_a = nullptr;
    bool accumulate = false;
    float alpha = 1.0f;
};

struct GroupedGemmOptions {
    int num_threads = 1;
    bool allow_fast_path = true;
};

struct GroupedGemmStats {
    int64_t dense_tasks = 0;
    int64_t csr_tasks = 0;
    int64_t structured24_tasks = 0;
    int64_t total_rows = 0;
    int64_t total_nnz = 0;
    double total_flops = 0.0;
};

// Execute all tasks. Empty tasks (m==0 || n==0 || k==0) are skipped after
// shape validation; if k==0 and !accumulate the C block is zeroed.
Status grouped_gemm_dispatch(const GroupedGemmTask* tasks, int64_t num_tasks,
                             const GroupedGemmOptions& opts = GroupedGemmOptions{},
                             GroupedGemmStats* stats = nullptr);

}  // namespace sparse
}  // namespace qwan
