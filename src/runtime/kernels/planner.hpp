// Bandwidth-aware kernel selection and planning.
//
// Given a hardware profile (memory bandwidth, compute, caches, SIMD level) and
// a problem shape, the planner estimates DRAM traffic and compute time for
// candidate kernels and selects the minimum-latency plan. Fusion is evaluated
// by the round-trip traffic it removes from intermediate tensors, not assumed.
#pragma once

#include <cstdint>
#include <string>

#include "attention_fused.hpp"
#include "common.hpp"
#include "layout.hpp"
#include "offload.hpp"

namespace qwan {
namespace kernels {

struct HardwareProfile {
    uint64_t bandwidth_bytes_per_second = 40ull * 1000ull * 1000ull * 1000ull;
    uint64_t flops_f32_per_second = 40ull * 1000ull * 1000ull * 1000ull;
    uint32_t threads = 1;
    size_t cache_line_bytes = kDefaultCacheLineBytes;
    size_t l1_bytes = kDefaultL1Bytes;
    size_t l2_bytes = kDefaultL2Bytes;
    size_t l3_bytes = 8ull * 1024ull * 1024ull;
    SimdLevel simd = SimdLevel::Scalar;
    HostProfile host;
};

// Populates cache geometry from the active SIMD probe and the supplied
// bandwidth/compute limits.
HardwareProfile make_hardware_profile(
    uint64_t bandwidth_bytes_per_second, uint64_t flops_f32_per_second,
    uint32_t threads = 1);

enum class KernelFamily : uint8_t {
    ScalarGemm = 0,
    SimdBlockedGemm = 1,
    FusedBlockedGemm = 2,
    FusedQuantGemm = 3,
    OffloadGpu = 4,
};

const char* kernel_family_name(KernelFamily family);

struct MatMulProblem {
    int64_t m = 1;
    int64_t n = 0;
    int64_t k = 0;
    ElementType weight_type = ElementType::F32;
    uint32_t weight_bits = 32;
    int64_t group_size = 0;  // quant group along K; 0 => per-row
    bool fused_epilogue = true;  // bias + norm + activation in fused form
    bool allow_offload = false;
};

struct KernelPlan {
    KernelFamily family = KernelFamily::ScalarGemm;
    SimdLevel simd = SimdLevel::Scalar;
    int64_t block_m = 1;
    int64_t block_n = 1;
    int64_t block_k = 1;
    bool fused_epilogue = false;
    bool quantized = false;
    bool offload = false;
    uint64_t weight_bytes = 0;
    uint64_t activation_bytes = 0;
    uint64_t intermediate_bytes_avoided = 0;
    uint64_t total_bytes = 0;
    uint64_t flops = 0;
    double memory_seconds = 0.0;
    double compute_seconds = 0.0;
    double estimated_seconds = 0.0;
    double bandwidth_utilization = 0.0;
    std::string rationale;
};

// Plans a fused (or plain) linear forward. The best plan is the candidate with
// minimum max(memory_seconds, compute_seconds); ties prefer fusion and the
// wider SIMD width.
KernelPlan plan_matmul(const MatMulProblem& problem,
                       const HardwareProfile& profile,
                       const OffloadCapabilities* device = nullptr);

// Returns the plan for an explicit candidate family/simd (useful for reports
// and regression comparisons). `out` must be non-null.
Status evaluate_matmul_candidate(const MatMulProblem& problem,
                                 const HardwareProfile& profile,
                                 KernelFamily family, SimdLevel simd,
                                 bool fused, const OffloadCapabilities* device,
                                 KernelPlan* out);

struct AttentionPlanProblem {
    FusedAttentionShape shape;
    bool backward = false;
    uint32_t kv_bits = 32;  // 32, 16, 8, or 4 for KV compression accounting
    bool allow_offload = false;
};

struct AttentionKernelPlan {
    int64_t tile_k = 64;
    int64_t score_tile_bytes = 0;
    bool fused = true;
    uint64_t q_elems = 0;
    uint64_t kv_elems = 0;
    uint64_t qkv_bytes = 0;
    uint64_t output_bytes = 0;
    uint64_t score_matrix_bytes_avoided = 0;
    uint64_t total_bytes = 0;
    uint64_t flops = 0;
    double memory_seconds = 0.0;
    double compute_seconds = 0.0;
    double estimated_seconds = 0.0;
    std::string rationale;
};

AttentionKernelPlan plan_attention(const AttentionPlanProblem& problem,
                                   const HardwareProfile& profile,
                                   const OffloadCapabilities* device = nullptr);

// Bandwidth saved by a linear plan relative to an unfused baseline with the
// same shape (f32 intermediate writes/reads plus norm pass). Returns bytes.
uint64_t unfused_epilogue_extra_bytes(int64_t m, int64_t n);

}  // namespace kernels
}  // namespace qwan
