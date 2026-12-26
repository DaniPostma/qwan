// Bandwidth-aware kernel planner.
#include "planner.hpp"

#include <algorithm>
#include <cmath>
#include <limits>
#include <string>

#include "fused_kernels.hpp"
#include "layout.hpp"
#include "simd.hpp"

namespace qwan {
namespace kernels {
namespace {

double simd_efficiency(SimdLevel level) {
    switch (level) {
        case SimdLevel::Avx2:
            return 1.0;
        case SimdLevel::Neon:
            return 0.70;
        case SimdLevel::Scalar:
            return 0.30;
    }
    return 0.30;
}

int simd_rank(SimdLevel level) {
    switch (level) {
        case SimdLevel::Scalar:
            return 0;
        case SimdLevel::Neon:
            return 4;
        case SimdLevel::Avx2:
            return 8;
    }
    return 0;
}

uint32_t effective_weight_bits(const MatMulProblem& p) {
    if (p.weight_bits > 0 && p.weight_bits < 32) return p.weight_bits;
    switch (p.weight_type) {
        case ElementType::F32:
            return 32;
        case ElementType::F16:
            return 16;
        case ElementType::I8:
            return 8;
        case ElementType::I4:
            return 4;
    }
    return 32;
}

}  // namespace

HardwareProfile make_hardware_profile(uint64_t bandwidth_bytes_per_second,
                                      uint64_t flops_f32_per_second,
                                      uint32_t threads) {
    HardwareProfile p;
    p.bandwidth_bytes_per_second = bandwidth_bytes_per_second;
    p.flops_f32_per_second = flops_f32_per_second;
    p.threads = threads == 0 ? 1 : threads;
    const SimdCapabilities caps = probe_simd();
    p.simd = caps.best;
    p.cache_line_bytes = caps.best == SimdLevel::Scalar ? 64 : 64;
    p.host.cpu_bandwidth_bytes_per_second = bandwidth_bytes_per_second;
    p.host.cpu_flops_f32_per_second = flops_f32_per_second;
    p.host.link_bandwidth_bytes_per_second = 10ull * 1000ull * 1000ull * 1000ull;
    return p;
}

const char* kernel_family_name(KernelFamily family) {
    switch (family) {
        case KernelFamily::ScalarGemm:
            return "scalar_gemm";
        case KernelFamily::SimdBlockedGemm:
            return "simd_blocked_gemm";
        case KernelFamily::FusedBlockedGemm:
            return "fused_blocked_gemm";
        case KernelFamily::FusedQuantGemm:
            return "fused_quant_gemm";
        case KernelFamily::OffloadGpu:
            return "offload_gpu";
    }
    return "unknown";
}

uint64_t unfused_epilogue_extra_bytes(int64_t m, int64_t n) {
    if (m <= 0 || n <= 0) return 0;
    return static_cast<uint64_t>(m) * static_cast<uint64_t>(n) *
           sizeof(float) * 2;
}

Status evaluate_matmul_candidate(const MatMulProblem& problem,
                                 const HardwareProfile& profile,
                                 KernelFamily family, SimdLevel simd,
                                 bool fused, const OffloadCapabilities* device,
                                 KernelPlan* out) {
    if (!out) return Status::error(StatusCode::InvalidArgument, "null plan output");
    if (problem.m < 0 || problem.n < 0 || problem.k < 0) {
        return Status::error(StatusCode::InvalidArgument, "negative dimensions");
    }
    if (family == KernelFamily::OffloadGpu) {
        // Offload candidates are evaluated in plan_matmul where the host
        // profile and transfer accounting are applied.
        return Status::error(StatusCode::Unsupported,
                             "OffloadGpu is evaluated by plan_matmul");
    }
    (void)device;
    KernelPlan plan;
    plan.family = family;
    plan.simd = family == KernelFamily::ScalarGemm ? SimdLevel::Scalar : simd;
    plan.fused_epilogue = fused;
    const bool quantized = (family == KernelFamily::FusedQuantGemm);
    plan.quantized = quantized;

    if (problem.m == 0 || problem.n == 0 || problem.k == 0) {
        plan.rationale = "zero-sized problem";
        *out = plan;
        return Status::success();
    }

    choose_gemm_block_sizes(problem.m, problem.n, problem.k, sizeof(float),
                            profile.cache_line_bytes, profile.l2_bytes,
                            &plan.block_m, &plan.block_n, &plan.block_k);
    if (plan.block_m <= 0) plan.block_m = 1;

    const uint32_t bits = effective_weight_bits(problem);
    const uint64_t packed_row_bytes =
        (static_cast<uint64_t>(problem.k) * bits + 7) / 8;
    const uint64_t f32_row_bytes =
        static_cast<uint64_t>(problem.k) * sizeof(float);
    const uint64_t row_sets = static_cast<uint64_t>(
        (problem.m + plan.block_m - 1) / plan.block_m);
    uint64_t weight_bytes = 0;
    if (quantized && bits < 32) {
        const int64_t groups = problem.group_size > 0
            ? (problem.k + problem.group_size - 1) / problem.group_size
            : 1;
        const uint64_t meta_per_row = static_cast<uint64_t>(groups) * 8ull;
        weight_bytes = static_cast<uint64_t>(problem.n) *
                       (packed_row_bytes + meta_per_row) * row_sets;
    } else if (bits < 32) {
        // Non-fused quant candidate is modeled as dequantize-to-f32 then GEMM.
        weight_bytes = static_cast<uint64_t>(problem.n) * f32_row_bytes * row_sets;
    } else {
        weight_bytes = static_cast<uint64_t>(problem.n) * packed_row_bytes * row_sets;
    }
    const uint64_t act_read = static_cast<uint64_t>(problem.m) *
                              static_cast<uint64_t>(problem.k) * sizeof(float);
    const uint64_t act_write = static_cast<uint64_t>(problem.m) *
                               static_cast<uint64_t>(problem.n) * sizeof(float);
    plan.weight_bytes = weight_bytes;
    plan.activation_bytes = act_read + act_write;
    plan.intermediate_bytes_avoided =
        fused ? unfused_epilogue_extra_bytes(problem.m, problem.n) : 0;
    plan.total_bytes = weight_bytes + act_read + act_write +
                       (fused ? 0 : unfused_epilogue_extra_bytes(problem.m, problem.n));
    plan.flops = static_cast<uint64_t>(2) * static_cast<uint64_t>(problem.m) *
                 static_cast<uint64_t>(problem.n) * static_cast<uint64_t>(problem.k);

    const double bw = static_cast<double>(
        std::max<uint64_t>(1, profile.bandwidth_bytes_per_second));
    plan.memory_seconds = static_cast<double>(plan.total_bytes) / bw;
    const double simd_factor = simd_efficiency(plan.simd);
    const double quant_factor = quantized ? 0.65 : 1.0;
    const double threads = static_cast<double>(
        std::min<uint32_t>(std::max<uint32_t>(1, profile.threads), 8));
    const double eff_flops = static_cast<double>(
        std::max<uint64_t>(1, profile.flops_f32_per_second)) *
        simd_factor * quant_factor * threads;
    plan.compute_seconds = static_cast<double>(plan.flops) / eff_flops;
    plan.estimated_seconds = std::max(plan.memory_seconds, plan.compute_seconds);
    plan.bandwidth_utilization = plan.estimated_seconds > 0.0
        ? plan.memory_seconds / plan.estimated_seconds
        : 0.0;
    plan.rationale = std::string(kernel_family_name(family)) + " " +
                     simd_level_name(plan.simd) +
                     (fused ? " fused" : " unfused") +
                     (quantized ? " quantized" : "") + " block=" +
                     std::to_string(plan.block_m) + "x" +
                     std::to_string(plan.block_n) + "x" +
                     std::to_string(plan.block_k);
    *out = plan;
    return Status::success();
}

KernelPlan plan_matmul(const MatMulProblem& problem,
                       const HardwareProfile& profile,
                       const OffloadCapabilities* device) {
    KernelPlan best;
    best.estimated_seconds = std::numeric_limits<double>::infinity();
    bool have = false;
    SimdLevel simd = profile.simd;
    if (simd == SimdLevel::Scalar) {
        const SimdCapabilities caps = probe_simd();
        if (caps.best != SimdLevel::Scalar) simd = caps.best;
    }

    auto consider = [&](const KernelPlan& cand) {
        if (!have) {
            best = cand;
            have = true;
            return;
        }
        if (cand.estimated_seconds < best.estimated_seconds) {
            best = cand;
            return;
        }
        if (cand.estimated_seconds == best.estimated_seconds) {
            if (cand.fused_epilogue && !best.fused_epilogue) {
                best = cand;
            } else if (cand.fused_epilogue == best.fused_epilogue &&
                       simd_rank(cand.simd) > simd_rank(best.simd)) {
                best = cand;
            }
        }
    };

    const bool quant_problem = effective_weight_bits(problem) < 32;
    KernelPlan p;
    Status st = evaluate_matmul_candidate(problem, profile, KernelFamily::ScalarGemm,
                                          SimdLevel::Scalar, false, device, &p);
    if (st.ok()) consider(p);
    if (simd != SimdLevel::Scalar) {
        st = evaluate_matmul_candidate(problem, profile,
                                       KernelFamily::SimdBlockedGemm, simd,
                                       false, device, &p);
        if (st.ok()) consider(p);
    }
    if (quant_problem) {
        st = evaluate_matmul_candidate(problem, profile,
                                       KernelFamily::FusedQuantGemm, simd, true,
                                       device, &p);
        if (st.ok()) consider(p);
    }
    st = evaluate_matmul_candidate(problem, profile,
                                   KernelFamily::FusedBlockedGemm, simd, true,
                                   device, &p);
    if (st.ok()) consider(p);

    if (problem.allow_offload && device && problem.m > 0 && problem.n > 0 &&
        problem.k > 0) {
        const uint32_t bits = effective_weight_bits(problem);
        const uint64_t packed_row_bytes =
            (static_cast<uint64_t>(problem.k) * bits + 7) / 8;
        const uint64_t weight_bytes = static_cast<uint64_t>(problem.n) *
                                      packed_row_bytes;
        const uint64_t act_bytes =
            static_cast<uint64_t>(problem.m) *
            (static_cast<uint64_t>(problem.k) + static_cast<uint64_t>(problem.n)) *
            sizeof(float);
        OffloadWorkload w;
        w.bytes_moved = weight_bytes + act_bytes;
        w.flops = static_cast<uint64_t>(2) * static_cast<uint64_t>(problem.m) *
                  static_cast<uint64_t>(problem.n) * static_cast<uint64_t>(problem.k);
        w.transfer_bytes = weight_bytes + static_cast<uint64_t>(problem.m) *
                                           static_cast<uint64_t>(problem.n) *
                                           sizeof(float);
        w.working_set_bytes = weight_bytes + act_bytes;
        w.inputs_resident = false;
        OffloadDecision d = decide_offload(w, profile.host, *device);
        if (d.use_device) {
            KernelPlan gpu;
            gpu.family = KernelFamily::OffloadGpu;
            gpu.simd = simd;
            gpu.offload = true;
            gpu.fused_epilogue = true;
            gpu.quantized = bits < 32;
            gpu.block_m = 1;
            gpu.block_n = 128;
            gpu.block_k = 64;
            gpu.weight_bytes = weight_bytes;
            gpu.activation_bytes = act_bytes;
            gpu.intermediate_bytes_avoided =
                unfused_epilogue_extra_bytes(problem.m, problem.n);
            gpu.total_bytes = w.bytes_moved;
            gpu.flops = w.flops;
            gpu.memory_seconds = device->bandwidth_bytes_per_second > 0
                ? static_cast<double>(w.bytes_moved) /
                      static_cast<double>(device->bandwidth_bytes_per_second)
                : std::numeric_limits<double>::infinity();
            gpu.compute_seconds = device->flops_f32_per_second > 0
                ? static_cast<double>(w.flops) /
                      static_cast<double>(device->flops_f32_per_second)
                : std::numeric_limits<double>::infinity();
            gpu.estimated_seconds = d.device_seconds;
            gpu.bandwidth_utilization = gpu.estimated_seconds > 0.0
                ? gpu.memory_seconds / gpu.estimated_seconds
                : 0.0;
            gpu.rationale = "igpu offload: " + d.reason + " (speedup=" +
                            std::to_string(d.speedup) + ")";
            consider(gpu);
        }
    }

    if (!have) {
        best.family = KernelFamily::ScalarGemm;
        best.simd = SimdLevel::Scalar;
        best.rationale = "no candidate evaluated";
    }
    return best;
}

AttentionKernelPlan plan_attention(const AttentionPlanProblem& problem,
                                   const HardwareProfile& profile,
                                   const OffloadCapabilities* device) {
    AttentionKernelPlan plan;
    const FusedAttentionShape& s = problem.shape;
    if (s.batch <= 0 || s.seq_q <= 0 || s.heads <= 0 || s.head_dim <= 0) {
        plan.rationale = "empty attention problem";
        return plan;
    }
    const uint64_t q_elems = static_cast<uint64_t>(s.batch) *
                             static_cast<uint64_t>(s.seq_q) *
                             static_cast<uint64_t>(s.heads) *
                             static_cast<uint64_t>(s.head_dim);
    const uint64_t kv_elems = static_cast<uint64_t>(s.batch) *
                              static_cast<uint64_t>(s.seq_k) *
                              static_cast<uint64_t>(s.kv_heads) *
                              static_cast<uint64_t>(s.head_dim);
    plan.q_elems = q_elems;
    plan.kv_elems = kv_elems;
    const uint32_t kv_bits = problem.kv_bits == 0 ? 32 : problem.kv_bits;
    const double kv_bytes_per_elem = static_cast<double>(kv_bits) / 8.0;
    plan.qkv_bytes = q_elems * sizeof(float) +
                     static_cast<uint64_t>(std::llround(
                         static_cast<double>(kv_elems) * 2.0 * kv_bytes_per_elem));
    plan.output_bytes = q_elems * sizeof(float);
    if (problem.backward) {
        plan.total_bytes = plan.qkv_bytes +
                           (q_elems * 2 + kv_elems * 2) * sizeof(float) +
                           plan.output_bytes;
    } else {
        plan.total_bytes = plan.qkv_bytes + plan.output_bytes;
    }
    plan.fused = true;
    plan.score_matrix_bytes_avoided =
        static_cast<uint64_t>(s.batch) * static_cast<uint64_t>(s.heads) *
        static_cast<uint64_t>(s.seq_q) * static_cast<uint64_t>(s.seq_k) *
        sizeof(float) * (problem.backward ? 32ull : 16ull);

    // Tile size keeps the score tile in L1 alongside q/d accumulators.
    const int64_t line_elems = std::max<int64_t>(
        1, static_cast<int64_t>(profile.cache_line_bytes / sizeof(float)));
    int64_t tile = static_cast<int64_t>(
        std::max<size_t>(64, profile.l1_bytes / 8) / (sizeof(float) * 4));
    tile = std::max<int64_t>(16, tile);
    tile = std::min<int64_t>(128, tile);
    tile = static_cast<int64_t>(align_up_u64(static_cast<uint64_t>(tile),
                                            static_cast<uint64_t>(line_elems)));
    if (s.seq_k > 0) tile = std::min<int64_t>(tile, s.seq_k);
    if (tile < 1) tile = 1;
    plan.tile_k = tile;
    plan.score_tile_bytes = tile * static_cast<int64_t>(sizeof(float));

    const double pair = static_cast<double>(s.batch) *
                        static_cast<double>(s.heads) *
                        static_cast<double>(s.seq_q) *
                        static_cast<double>(s.seq_k) *
                        static_cast<double>(s.head_dim);
    const double flop_factor = problem.backward ? 10.0 : 4.0;
    plan.flops = static_cast<uint64_t>(std::llround(pair * flop_factor));
    const double bw = static_cast<double>(
        std::max<uint64_t>(1, profile.bandwidth_bytes_per_second));
    plan.memory_seconds = static_cast<double>(plan.total_bytes) / bw;
    const double simd_factor = simd_efficiency(profile.simd);
    const double eff_flops = static_cast<double>(
        std::max<uint64_t>(1, profile.flops_f32_per_second)) * simd_factor *
        static_cast<double>(std::min<uint32_t>(std::max<uint32_t>(1, profile.threads), 8));
    plan.compute_seconds = static_cast<double>(plan.flops) / eff_flops;
    plan.estimated_seconds = std::max(plan.memory_seconds, plan.compute_seconds);
    plan.rationale = std::string("fused online-softmax attention tile_k=") +
                     std::to_string(plan.tile_k) +
                     (problem.backward ? " backward" : " forward");

    if (problem.allow_offload && device && device->supports_compute_shaders &&
        s.seq_k > 0) {
        OffloadWorkload w;
        w.bytes_moved = plan.total_bytes;
        w.flops = plan.flops;
        w.transfer_bytes = plan.qkv_bytes + plan.output_bytes;
        w.working_set_bytes = plan.total_bytes;
        OffloadDecision d = decide_offload(w, profile.host, *device);
        if (d.use_device && d.device_seconds < plan.estimated_seconds) {
            plan.estimated_seconds = d.device_seconds;
            plan.rationale += "; offload preferred: " + d.reason;
        }
    }
    return plan;
}

}  // namespace kernels
}  // namespace qwan
