// Fused linear kernels and quantized-weight fusion hooks.
#include "fused_kernels.hpp"

#include <algorithm>
#include <cmath>
#include <cstring>

#include "simd.hpp"

namespace qwan {
namespace kernels {
namespace {

int64_t clamp_row_block(int64_t rb, int64_t m) {
    if (rb <= 0) rb = 1;
    if (rb > 64) rb = 64;
    if (m > 0 && rb > m) rb = m;
    return rb;
}

void apply_row_epilogue(float* row, int64_t n, const FusedLinearConfig& cfg,
                        const float* gamma, const float* beta) {
    const bool has_norm = cfg.norm != NormKind::None;
    if (!has_norm) {
        if (cfg.activation != ActivationKind::None && n > 0) {
            simd_activation_row(row, row, static_cast<size_t>(n), cfg.activation);
        }
        return;
    }
    auto do_norm = [&]() {
        if (n <= 0) return;
        if (cfg.norm == NormKind::LayerNorm) {
            simd_layernorm_row(row, gamma, beta, row, static_cast<size_t>(n),
                               cfg.norm_eps);
        } else {
            simd_rmsnorm_row(row, gamma, beta, row, static_cast<size_t>(n),
                             cfg.norm_eps);
        }
    };
    auto do_act = [&]() {
        if (n > 0 && cfg.activation != ActivationKind::None) {
            simd_activation_row(row, row, static_cast<size_t>(n), cfg.activation);
        }
    };
    if (cfg.norm_placement == NormPlacement::BeforeActivation) {
        do_norm();
        do_act();
    } else {
        do_act();
        do_norm();
    }
}

Status validate_epilogue_params(const FusedLinearConfig& cfg, int64_t n,
                                const float* gamma, const float* beta,
                                const float* residual, int64_t residual_ld,
                                bool check_residual, std::string* error) {
    auto fail = [&](const char* msg) {
        if (error) *error = msg;
        return Status::error(StatusCode::InvalidArgument, msg);
    };
    if (cfg.norm == NormKind::LayerNorm || cfg.norm == NormKind::RmsNorm) {
        if (!std::isfinite(cfg.norm_eps) || cfg.norm_eps < 0.0f) {
            return fail("norm_eps must be finite and non-negative");
        }
        if (n > 0 && gamma == nullptr) return fail("norm requires gamma");
        (void)beta;  // beta is optional (identity when null)
    }
    if (check_residual && cfg.add_residual) {
        if (n > 0 && residual == nullptr) return fail("residual requested but null");
        if (n > 0 && residual_ld < n) return fail("residual_ld < n");
    }
    return Status::success();
}

}  // namespace

Status validate_fused_linear(const FusedLinearParams& p,
                             const FusedLinearConfig& cfg,
                             std::string* error) {
    auto fail = [&](StatusCode code, const char* msg) {
        if (error) *error = msg;
        return Status::error(code, msg);
    };
    if (p.m < 0 || p.k < 0 || p.n < 0) return fail(StatusCode::InvalidArgument, "negative dimensions");
    const int64_t need_out = p.m * p.n;
    if (need_out > 0) {
        if (!p.out) return fail(StatusCode::InvalidArgument, "null out");
        if (p.out_ld < p.n) return fail(StatusCode::InvalidArgument, "out_ld < n");
    }
    if (p.m > 0 && p.k > 0) {
        if (!p.a) return fail(StatusCode::InvalidArgument, "null a");
        if (p.a_ld < p.k) return fail(StatusCode::InvalidArgument, "a_ld < k");
    }
    if (p.n > 0 && p.k > 0) {
        if (!p.w) return fail(StatusCode::InvalidArgument, "null w");
        if (p.w_ld < p.k) return fail(StatusCode::InvalidArgument, "w_ld < k");
    }
    return validate_epilogue_params(cfg, p.n, p.gamma, p.beta, p.residual,
                                    p.residual_ld, true, error);
}

Status fused_linear_forward(const FusedLinearParams& p,
                            const FusedLinearConfig& cfg) {
    std::string err;
    Status st = validate_fused_linear(p, cfg, &err);
    if (!st.ok()) return st;
    if (p.m == 0 || p.n == 0) return Status::success();

    const int64_t rb = clamp_row_block(cfg.row_block, p.m);
    const int64_t m = p.m, n = p.n, k = p.k;
    for (int64_t r0 = 0; r0 < m; r0 += rb) {
        const int64_t rend = std::min(m, r0 + rb);
        const int64_t rows = rend - r0;
        for (int64_t j = 0; j < n; ++j) {
            const float base = p.bias ? p.bias[j] : 0.0f;
            const float* wrow = k > 0 ? p.w + j * p.w_ld : nullptr;
            for (int64_t r = r0; r < rend; ++r) {
                const float dot = k > 0
                    ? simd_dot_f32(p.a + r * p.a_ld, wrow, static_cast<size_t>(k))
                    : 0.0f;
                p.out[r * p.out_ld + j] = dot + base;
            }
        }
        (void)rows;
        for (int64_t r = r0; r < rend; ++r) {
            float* row = p.out + r * p.out_ld;
            if (cfg.add_residual) {
                const float* res = p.residual + r * p.residual_ld;
                for (int64_t j = 0; j < n; ++j) {
                    row[j] += cfg.residual_scale * res[j];
                }
            }
            apply_row_epilogue(row, n, cfg, p.gamma, p.beta);
        }
    }
    return Status::success();
}

Status fused_linear_forward_paneled(const FusedLinearParams& p,
                                    const FusedLinearConfig& cfg,
                                    const float* w_panels,
                                    const KPanelLayout& panel_layout) {
    std::string err;
    Status st = validate_fused_linear(p, cfg, &err);
    if (!st.ok()) return st;
    if (panel_layout.rows != p.n || panel_layout.cols != p.k) {
        return Status::error(StatusCode::ShapeMismatch,
                             "panel layout does not match N x K");
    }
    st = validate_kpanel_layout(panel_layout, &err);
    if (!st.ok()) return st;
    if (panel_layout.total_elems > 0 && !w_panels) {
        return Status::error(StatusCode::InvalidArgument, "null paneled weights");
    }
    if (p.m == 0 || p.n == 0) return Status::success();

    const int64_t rb = clamp_row_block(cfg.row_block, p.m);
    const int64_t m = p.m, n = p.n, k = p.k;
    for (int64_t r0 = 0; r0 < m; r0 += rb) {
        const int64_t rend = std::min(m, r0 + rb);
        const int64_t rows = rend - r0;
        float acc[64];
        for (int64_t j = 0; j < n; ++j) {
            const float base = p.bias ? p.bias[j] : 0.0f;
            for (int64_t i = 0; i < rows; ++i) acc[i] = base;
            for (int64_t panel = 0; panel < panel_layout.panel_count; ++panel) {
                const int64_t k0 = panel * panel_layout.k_block;
                const int64_t kc = std::min(panel_layout.k_block, k - k0);
                const float* wp = w_panels + panel * panel_layout.panel_elems +
                                  j * panel_layout.k_panel_stride;
                for (int64_t i = 0; i < rows; ++i) {
                    const float* ar = p.a + (r0 + i) * p.a_ld + k0;
                    acc[i] += simd_dot_f32(ar, wp, static_cast<size_t>(kc));
                }
            }
            for (int64_t i = 0; i < rows; ++i) {
                p.out[(r0 + i) * p.out_ld + j] = acc[i];
            }
        }
        for (int64_t r = r0; r < rend; ++r) {
            float* row = p.out + r * p.out_ld;
            if (cfg.add_residual) {
                const float* res = p.residual + r * p.residual_ld;
                for (int64_t j = 0; j < n; ++j) {
                    row[j] += cfg.residual_scale * res[j];
                }
            }
            apply_row_epilogue(row, n, cfg, p.gamma, p.beta);
        }
    }
    return Status::success();
}

Status fused_norm_activation_rows(const float* in, int64_t in_ld, float* out,
                                  int64_t out_ld, int64_t rows, int64_t cols,
                                  NormKind norm, ActivationKind activation,
                                  NormPlacement placement, const float* gamma,
                                  const float* beta, float eps) {
    if (rows < 0 || cols < 0) {
        return Status::error(StatusCode::InvalidArgument, "negative dimensions");
    }
    if (rows == 0 || cols == 0) return Status::success();
    if (!in || !out) return Status::error(StatusCode::InvalidArgument, "null row buffer");
    if (in_ld < cols || out_ld < cols) {
        return Status::error(StatusCode::InvalidArgument, "ld < cols");
    }
    if (norm != NormKind::None) {
        if (!std::isfinite(eps) || eps < 0.0f) {
            return Status::error(StatusCode::InvalidArgument, "invalid eps");
        }
        if (!gamma) {
            return Status::error(StatusCode::InvalidArgument, "norm requires gamma");
        }
    }
    AlignedBuffer scratch;
    Status st = scratch.allocate(static_cast<size_t>(cols) * sizeof(float),
                                 kDefaultCacheLineBytes);
    if (!st.ok()) return st;
    float* tmp = scratch.as_f32();
    auto do_norm = [&](const float* src, float* dst) {
        if (norm == NormKind::LayerNorm) {
            simd_layernorm_row(src, gamma, beta, dst, static_cast<size_t>(cols), eps);
        } else {
            simd_rmsnorm_row(src, gamma, beta, dst, static_cast<size_t>(cols), eps);
        }
    };
    for (int64_t r = 0; r < rows; ++r) {
        const float* src = in + r * in_ld;
        float* dst = out + r * out_ld;
        if (norm == NormKind::None) {
            if (activation == ActivationKind::None) {
                if (src != dst) std::memmove(dst, src, static_cast<size_t>(cols) * sizeof(float));
            } else {
                simd_activation_row(src, dst, static_cast<size_t>(cols), activation);
            }
            continue;
        }
        if (placement == NormPlacement::BeforeActivation) {
            do_norm(src, dst);
            if (activation != ActivationKind::None) {
                simd_activation_row(dst, dst, static_cast<size_t>(cols), activation);
            }
        } else {
            if (activation == ActivationKind::None) {
                do_norm(src, dst);
            } else {
                simd_activation_row(src, tmp, static_cast<size_t>(cols), activation);
                do_norm(tmp, dst);
            }
        }
    }
    return Status::success();
}

// ---------------------------------------------------------------------------
// Quantized weights
// ---------------------------------------------------------------------------

int64_t quant_groups_per_row(const QuantWeightDesc& w) {
    if (w.cols <= 0) return 0;
    if (w.group_size <= 0) return 1;
    return (w.cols + w.group_size - 1) / w.group_size;
}

size_t quant_scale_count(const QuantWeightDesc& w) {
    const int64_t groups = quant_groups_per_row(w);
    const int64_t total = w.rows * groups;
    if (total <= 0) return 0;
    return static_cast<size_t>(total);
}

size_t quant_packed_row_bytes(const QuantWeightDesc& w) {
    if (w.cols <= 0) return 0;
    if (w.format == QuantFormat::Int8) return static_cast<size_t>(w.cols);
    return static_cast<size_t>((w.cols + 1) / 2);
}

uint64_t quant_weight_payload_bytes(const QuantWeightDesc& w) {
    if (w.rows <= 0 || w.cols <= 0) return 0;
    const uint64_t row_bytes = w.row_stride_bytes > 0
        ? static_cast<uint64_t>(w.row_stride_bytes)
        : static_cast<uint64_t>(quant_packed_row_bytes(w));
    return static_cast<uint64_t>(w.rows) * row_bytes;
}

uint64_t quant_weight_metadata_bytes(const QuantWeightDesc& w) {
    const uint64_t scales = static_cast<uint64_t>(quant_scale_count(w)) * sizeof(float);
    const uint64_t zps = w.zero_points ? scales : 0;
    return scales + zps;
}

Status validate_quant_weight(const QuantWeightDesc& w, std::string* error) {
    auto fail = [&](const char* msg) {
        if (error) *error = msg;
        return Status::error(StatusCode::InvalidArgument, msg);
    };
    if (w.rows < 0 || w.cols < 0) return fail("negative weight dimensions");
    if (w.format != QuantFormat::Int8 && w.format != QuantFormat::Int4 &&
        w.format != QuantFormat::Int4Group) {
        return fail("unknown quant format");
    }
    if (w.group_size < 0) return fail("negative group_size");
    if (w.format == QuantFormat::Int8 && w.group_size > 0) {
        // Group metadata is permitted with int8; no rejection needed.
    }
    if (w.rows == 0 || w.cols == 0) return Status::success();
    if (!w.data) return fail("null quantized weight data");
    const size_t min_row = quant_packed_row_bytes(w);
    if (w.row_stride_bytes != 0 &&
        (w.row_stride_bytes < 0 || static_cast<size_t>(w.row_stride_bytes) < min_row)) {
        return fail("row_stride_bytes smaller than packed row");
    }
    if (!w.scales) return fail("null scales");
    return Status::success();
}

Status quant_dequantize_row(const QuantWeightDesc& w, int64_t row,
                            int64_t k_begin, int64_t k_count, float* dst) {
    std::string err;
    Status st = validate_quant_weight(w, &err);
    if (!st.ok()) return st;
    if (row < 0 || row >= w.rows) {
        return Status::error(StatusCode::OutOfBounds, "row out of range");
    }
    if (k_begin < 0 || k_count < 0 || k_begin > w.cols - k_count) {
        return Status::error(StatusCode::OutOfBounds, "column range out of bounds");
    }
    if (k_count == 0) return Status::success();
    if (!dst) return Status::error(StatusCode::InvalidArgument, "null dst");

    const int64_t groups = quant_groups_per_row(w);
    const int64_t eff_group = w.group_size > 0 ? w.group_size : w.cols;
    const size_t row_bytes = w.row_stride_bytes > 0
        ? static_cast<size_t>(w.row_stride_bytes)
        : quant_packed_row_bytes(w);
    const uint8_t* base = static_cast<const uint8_t*>(w.data) +
                          static_cast<size_t>(row) * row_bytes;
    for (int64_t i = 0; i < k_count; ++i) {
        const int64_t k = k_begin + i;
        const int64_t group = k / eff_group;
        const size_t sidx = static_cast<size_t>(row * groups + group);
        const float scale = w.scales[sidx];
        const float zp = w.zero_points ? w.zero_points[sidx] : 0.0f;
        float q = 0.0f;
        if (w.format == QuantFormat::Int8) {
            const int8_t v = static_cast<int8_t>(base[k]);
            q = static_cast<float>(v);
        } else {
            const uint8_t byte = base[k / 2];
            const uint8_t nib = (k & 1) ? static_cast<uint8_t>((byte >> 4) & 0x0Fu)
                                        : static_cast<uint8_t>(byte & 0x0Fu);
            const int v = nib >= 8 ? static_cast<int>(nib) - 16
                                   : static_cast<int>(nib);
            q = static_cast<float>(v);
        }
        dst[i] = (q - zp) * scale;
    }
    return Status::success();
}

Status quant_fused_matmul(const QuantFusedMatMulParams& p,
                          const QuantWeightDesc& w,
                          const FusedLinearConfig& cfg,
                          const QuantFusionHooks* hooks) {
    auto fail = [&](StatusCode code, const char* msg) {
        return Status::error(code, msg);
    };
    std::string err;
    Status st = validate_quant_weight(w, &err);
    if (!st.ok()) return st;
    if (p.m < 0) return fail(StatusCode::InvalidArgument, "negative m");
    const int64_t m = p.m;
    const int64_t n = w.rows;
    const int64_t k = w.cols;
    if (m > 0 && n > 0) {
        if (!p.out) return fail(StatusCode::InvalidArgument, "null out");
        if (p.out_ld < n) return fail(StatusCode::InvalidArgument, "out_ld < n");
    }
    if (m > 0 && k > 0) {
        if (!p.a) return fail(StatusCode::InvalidArgument, "null a");
        if (p.a_ld < k) return fail(StatusCode::InvalidArgument, "a_ld < k");
    }
    st = validate_epilogue_params(cfg, n, p.gamma, p.beta, p.residual,
                                  p.residual_ld, true, &err);
    if (!st.ok()) return st;
    if (m == 0 || n == 0) return Status::success();

    AlignedBuffer row_buf;
    if (k > 0) {
        st = row_buf.allocate(static_cast<size_t>(k) * sizeof(float),
                              kDefaultCacheLineBytes);
        if (!st.ok()) return st;
    }
    float* wrow = k > 0 ? row_buf.as_f32() : nullptr;
    const int64_t rb = clamp_row_block(cfg.row_block, m);

    auto dequant = [&](int64_t j) -> Status {
        if (k == 0) return Status::success();
        if (hooks && hooks->dequantize_row) {
            return hooks->dequantize_row(w, j, 0, k, wrow, hooks->user);
        }
        return quant_dequantize_row(w, j, 0, k, wrow);
    };

    for (int64_t r0 = 0; r0 < m; r0 += rb) {
        const int64_t rend = std::min(m, r0 + rb);
        for (int64_t j = 0; j < n; ++j) {
            st = dequant(j);
            if (!st.ok()) return st;
            const float base = p.bias ? p.bias[j] : 0.0f;
            for (int64_t r = r0; r < rend; ++r) {
                const float dot = k > 0
                    ? simd_dot_f32(p.a + r * p.a_ld, wrow, static_cast<size_t>(k))
                    : 0.0f;
                p.out[r * p.out_ld + j] = dot + base;
            }
        }
        for (int64_t r = r0; r < rend; ++r) {
            float* row = p.out + r * p.out_ld;
            if (cfg.add_residual) {
                const float* res = p.residual + r * p.residual_ld;
                for (int64_t j = 0; j < n; ++j) {
                    row[j] += cfg.residual_scale * res[j];
                }
            }
            apply_row_epilogue(row, n, cfg, p.gamma, p.beta);
            if (hooks && hooks->epilogue_row) {
                st = hooks->epilogue_row(row, n, cfg, hooks->user);
                if (!st.ok()) return st;
            }
        }
    }
    return Status::success();
}

LinearTrafficEstimate estimate_linear_traffic(int64_t m, int64_t n, int64_t k,
                                              ElementType weight_type,
                                              uint32_t weight_bits,
                                              bool fused_epilogue) {
    LinearTrafficEstimate est;
    if (m <= 0 || n <= 0 || k <= 0) return est;
    const uint64_t weight_row_bytes =
        (static_cast<uint64_t>(k) * weight_bits + 7) / 8;
    const uint64_t row_blocks = static_cast<uint64_t>((m + 3) / 4);
    est.weight_bytes = static_cast<uint64_t>(n) * weight_row_bytes * row_blocks;
    est.activation_read_bytes = static_cast<uint64_t>(m) *
                                static_cast<uint64_t>(k) * sizeof(float);
    est.activation_write_bytes = static_cast<uint64_t>(m) *
                                 static_cast<uint64_t>(n) * sizeof(float);
    (void)weight_type;
    // Unfused matmul->(norm/activation) would write and re-read the M x N
    // intermediate once; a fused epilogue removes that round trip.
    if (fused_epilogue) {
        est.intermediate_bytes_avoided =
            static_cast<uint64_t>(m) * static_cast<uint64_t>(n) *
            sizeof(float) * 2;
    }
    est.total_bytes = est.weight_bytes + est.activation_read_bytes +
                      est.activation_write_bytes;
    return est;
}

}  // namespace kernels
}  // namespace qwan
