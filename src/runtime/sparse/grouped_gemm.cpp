// QWAN runtime sparsity/MoE: grouped GEMM dispatch across dense/CSR/2:4 paths.
#include "grouped_gemm.hpp"

#include <cmath>

#include "../dense/matmul.hpp"

namespace qwan {
namespace sparse {

Status grouped_gemm_dispatch(const GroupedGemmTask* tasks, int64_t num_tasks,
                             const GroupedGemmOptions& opts,
                             GroupedGemmStats* stats) {
    if (num_tasks < 0) {
        return invalid_argument("grouped_gemm_dispatch: negative num_tasks");
    }
    if (num_tasks > 0 && tasks == nullptr) {
        return invalid_argument("grouped_gemm_dispatch: null tasks");
    }
    GroupedGemmStats local{};
    for (int64_t i = 0; i < num_tasks; ++i) {
        const GroupedGemmTask& t = tasks[i];
        if (t.m < 0 || t.n < 0 || t.k < 0) {
            return invalid_argument("grouped_gemm_dispatch: negative dimension");
        }
        if (!std::isfinite(t.alpha)) {
            return invalid_argument("grouped_gemm_dispatch: non-finite alpha");
        }
        if (t.c == nullptr && t.m > 0 && t.n > 0) {
            return invalid_argument("grouped_gemm_dispatch: null output");
        }
        if (t.backend == GemmBackend::Dense) {
            local.dense_tasks += 1;
        } else if (t.backend == GemmBackend::Csr) {
            local.csr_tasks += 1;
        } else if (t.backend == GemmBackend::Structured24) {
            local.structured24_tasks += 1;
        } else {
            return invalid_argument("grouped_gemm_dispatch: unknown backend");
        }
        local.total_rows += t.m;

        if (t.m == 0 || t.n == 0) {
            continue;
        }
        if (t.k == 0) {
            if (!t.accumulate) {
                const int64_t count = t.m * t.n;
                for (int64_t j = 0; j < count; ++j) t.c[j] = 0.0f;
            }
            continue;
        }
        if (t.b == nullptr) {
            return invalid_argument("grouped_gemm_dispatch: null B operand");
        }
        if (t.backend == GemmBackend::Dense) {
            if (t.a == nullptr) {
                return invalid_argument("grouped_gemm_dispatch: null dense A");
            }
            dense::GemmOptions gopts;
            gopts.alpha = t.alpha;
            gopts.beta = t.accumulate ? 1.0f : 0.0f;
            gopts.transpose_a = false;
            gopts.transpose_b = false;
            gopts.num_threads = opts.num_threads;
            gopts.allow_fast_path = opts.allow_fast_path;
            const ConstTensorView av = dense::make_f32_view(t.a, {t.m, t.k});
            const ConstTensorView bv = dense::make_f32_view(t.b, {t.k, t.n});
            const TensorView cv = dense::make_f32_view(t.c, {t.m, t.n});
            Status s = dense::gemm(av, bv, cv, gopts);
            if (!s.ok()) return s;
            local.total_nnz += t.m * t.k;
            local.total_flops +=
                2.0 * static_cast<double>(t.m) * static_cast<double>(t.n) *
                static_cast<double>(t.k);
        } else if (t.backend == GemmBackend::Csr) {
            if (t.csr_a == nullptr) {
                return invalid_argument("grouped_gemm_dispatch: null CSR A");
            }
            const CsrMatrix& a = *t.csr_a;
            if (a.rows != t.m || a.cols != t.k) {
                return shape_mismatch("grouped_gemm_dispatch: CSR shape mismatch");
            }
            Status s = spmm_csr(a, t.b, t.n, t.c, t.accumulate, t.alpha);
            if (!s.ok()) return s;
            local.total_nnz += a.nnz();
            local.total_flops +=
                2.0 * static_cast<double>(a.nnz()) * static_cast<double>(t.n);
        } else {
            if (t.s24_a == nullptr) {
                return invalid_argument("grouped_gemm_dispatch: null 2:4 A");
            }
            const Sparse24Matrix& a = *t.s24_a;
            if (a.rows != t.m || a.cols != t.k) {
                return shape_mismatch("grouped_gemm_dispatch: 2:4 shape mismatch");
            }
            Status s = spmm_24(a, t.b, t.n, t.c, t.accumulate, t.alpha);
            if (!s.ok()) return s;
            local.total_nnz += a.nnz();
            local.total_flops +=
                2.0 * static_cast<double>(a.nnz()) * static_cast<double>(t.n);
        }
    }
    if (stats != nullptr) *stats = local;
    return Status::success();
}

}  // namespace sparse
}  // namespace qwan
