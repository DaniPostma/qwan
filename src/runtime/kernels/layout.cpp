// Cache-line-aware and blocked layouts.
#include "layout.hpp"

#include <algorithm>
#include <cstring>
#include <limits>

namespace qwan {
namespace kernels {

Status validate_blocked_layout(const BlockedLayoutSpec& spec,
                               std::string* error) {
    auto fail = [&](const char* msg) {
        if (error) *error = msg;
        return Status::error(StatusCode::InvalidArgument, msg);
    };
    if (spec.rows < 0 || spec.cols < 0) return fail("negative matrix dimensions");
    if (spec.block_rows <= 0 || spec.block_cols <= 0) return fail("block sizes must be positive");
    if (spec.tile_col_stride < spec.block_cols) return fail("tile_col_stride < block_cols");
    int64_t rt = 0, ct = 0, pr = 0, pc = 0, te = 0, total = 0;
    if (!checked_mul(spec.rows == 0 ? 0 : (spec.rows + spec.block_rows - 1) / spec.block_rows,
                     spec.block_rows, pr)) {
        return fail("padded rows overflow");
    }
    rt = spec.rows == 0 ? 0 : (spec.rows + spec.block_rows - 1) / spec.block_rows;
    ct = spec.cols == 0 ? 0 : (spec.cols + spec.block_cols - 1) / spec.block_cols;
    if (!checked_mul(ct, spec.block_cols, pc)) return fail("padded cols overflow");
    if (!checked_mul(spec.block_rows, spec.tile_col_stride, te)) {
        return fail("tile size overflow");
    }
    int64_t tiles = 0;
    if (!checked_mul(rt, ct, tiles)) return fail("tile count overflow");
    if (!checked_mul(te, tiles, total)) return fail("total size overflow");
    if (spec.row_tiles != rt || spec.col_tiles != ct || spec.padded_rows != pr ||
        spec.padded_cols != pc || spec.tile_elems != te || spec.total_elems != total) {
        return fail("inconsistent blocked layout metadata");
    }
    return Status::success();
}

BlockedLayoutSpec make_blocked_layout(int64_t rows, int64_t cols,
                                      int64_t block_rows, int64_t block_cols,
                                      size_t cache_line_bytes) {
    BlockedLayoutSpec spec;
    spec.rows = rows;
    spec.cols = cols;
    spec.block_rows = block_rows;
    spec.block_cols = block_cols;
    if (rows < 0 || cols < 0 || block_rows <= 0 || block_cols <= 0) {
        spec.total_elems = -1;
        return spec;
    }
    if (cache_line_bytes < sizeof(float) || !is_power_of_two(cache_line_bytes)) {
        cache_line_bytes = kDefaultCacheLineBytes;
    }
    const int64_t line_elems = static_cast<int64_t>(cache_line_bytes / sizeof(float));
    spec.tile_col_stride = static_cast<int64_t>(
        align_up_u64(static_cast<uint64_t>(block_cols),
                     static_cast<uint64_t>(line_elems)));
    spec.row_tiles = rows == 0 ? 0 : (rows + block_rows - 1) / block_rows;
    spec.col_tiles = cols == 0 ? 0 : (cols + block_cols - 1) / block_cols;
    int64_t pr = 0, pc = 0, te = 0, tiles = 0, total = 0;
    if (!checked_mul(spec.row_tiles, block_rows, pr) ||
        !checked_mul(spec.col_tiles, block_cols, pc) ||
        !checked_mul(block_rows, spec.tile_col_stride, te) ||
        !checked_mul(spec.row_tiles, spec.col_tiles, tiles) ||
        !checked_mul(te, tiles, total)) {
        spec.total_elems = -1;
        return spec;
    }
    spec.padded_rows = pr;
    spec.padded_cols = pc;
    spec.tile_elems = te;
    spec.total_elems = total;
    return spec;
}

Status BlockedMatrix::allocate(int64_t rows, int64_t cols, int64_t block_rows,
                               int64_t block_cols, size_t cache_line_bytes) {
    BlockedLayoutSpec spec =
        make_blocked_layout(rows, cols, block_rows, block_cols, cache_line_bytes);
    std::string err;
    Status st = validate_blocked_layout(spec, &err);
    if (!st.ok()) return st;
    const uint64_t bytes64 = static_cast<uint64_t>(spec.total_elems) * sizeof(float);
    if (bytes64 > static_cast<uint64_t>(std::numeric_limits<size_t>::max())) {
        return Status::error(StatusCode::OutOfBounds, "blocked matrix allocation too large");
    }
    AlignedBuffer buf;
    st = buf.allocate(static_cast<size_t>(bytes64), kDefaultCacheLineBytes);
    if (!st.ok()) return st;
    std::memset(buf.data(), 0, buf.size());
    spec_ = spec;
    storage_ = std::move(buf);
    data_ = storage_.as_f32();
    return Status::success();
}

Status BlockedMatrix::pack(const float* src, int64_t src_ld, int64_t rows,
                           int64_t cols) {
    if (!valid()) return Status::error(StatusCode::InvalidArgument, "matrix not allocated");
    if (src == nullptr) return Status::error(StatusCode::InvalidArgument, "null source");
    if (rows != spec_.rows || cols != spec_.cols) {
        return Status::error(StatusCode::ShapeMismatch, "pack shape does not match layout");
    }
    if (src_ld < cols) return Status::error(StatusCode::InvalidArgument, "src_ld < cols");
    std::memset(data_, 0, storage_.size());
    for (int64_t tr = 0; tr < spec_.row_tiles; ++tr) {
        for (int64_t tc = 0; tc < spec_.col_tiles; ++tc) {
            float* tile = tile_ptr(tr, tc);
            const int64_t r0 = tr * spec_.block_rows;
            const int64_t c0 = tc * spec_.block_cols;
            const int64_t re = std::min(spec_.block_rows, spec_.rows - r0);
            const int64_t ce = std::min(spec_.block_cols, spec_.cols - c0);
            for (int64_t i = 0; i < re; ++i) {
                std::memcpy(tile + i * spec_.tile_col_stride,
                            src + (r0 + i) * src_ld + c0,
                            static_cast<size_t>(ce) * sizeof(float));
            }
        }
    }
    return Status::success();
}

Status BlockedMatrix::unpack(float* dst, int64_t dst_ld) const {
    if (!valid()) return Status::error(StatusCode::InvalidArgument, "matrix not allocated");
    if (dst == nullptr) return Status::error(StatusCode::InvalidArgument, "null destination");
    if (dst_ld < spec_.cols) return Status::error(StatusCode::InvalidArgument, "dst_ld < cols");
    for (int64_t tr = 0; tr < spec_.row_tiles; ++tr) {
        for (int64_t tc = 0; tc < spec_.col_tiles; ++tc) {
            const float* tile = tile_ptr(tr, tc);
            const int64_t r0 = tr * spec_.block_rows;
            const int64_t c0 = tc * spec_.block_cols;
            const int64_t re = std::min(spec_.block_rows, spec_.rows - r0);
            const int64_t ce = std::min(spec_.block_cols, spec_.cols - c0);
            for (int64_t i = 0; i < re; ++i) {
                std::memcpy(dst + (r0 + i) * dst_ld + c0,
                            tile + i * spec_.tile_col_stride,
                            static_cast<size_t>(ce) * sizeof(float));
            }
        }
    }
    return Status::success();
}

float BlockedMatrix::at(int64_t r, int64_t c) const {
    if (!valid() || r < 0 || c < 0 || r >= spec_.rows || c >= spec_.cols) return 0.0f;
    const int64_t tr = r / spec_.block_rows;
    const int64_t tc = c / spec_.block_cols;
    const int64_t lr = r % spec_.block_rows;
    const int64_t lc = c % spec_.block_cols;
    return data_[tr * spec_.col_tiles * spec_.tile_elems + tc * spec_.tile_elems +
                 lr * spec_.tile_col_stride + lc];
}

void BlockedMatrix::set(int64_t r, int64_t c, float value) {
    if (!valid() || r < 0 || c < 0 || r >= spec_.rows || c >= spec_.cols) return;
    const int64_t tr = r / spec_.block_rows;
    const int64_t tc = c / spec_.block_cols;
    const int64_t lr = r % spec_.block_rows;
    const int64_t lc = c % spec_.block_cols;
    data_[tr * spec_.col_tiles * spec_.tile_elems + tc * spec_.tile_elems +
          lr * spec_.tile_col_stride + lc] = value;
}

int64_t BlockedMatrix::tile_row_extent(int64_t tr) const {
    if (!valid() || tr < 0 || tr >= spec_.row_tiles) return 0;
    return std::min(spec_.block_rows, spec_.rows - tr * spec_.block_rows);
}

int64_t BlockedMatrix::tile_col_extent(int64_t tc) const {
    if (!valid() || tc < 0 || tc >= spec_.col_tiles) return 0;
    return std::min(spec_.block_cols, spec_.cols - tc * spec_.block_cols);
}

const float* BlockedMatrix::tile_ptr(int64_t tr, int64_t tc) const {
    if (!valid() || tr < 0 || tr >= spec_.row_tiles || tc < 0 || tc >= spec_.col_tiles) {
        return nullptr;
    }
    return data_ + (tr * spec_.col_tiles + tc) * spec_.tile_elems;
}

float* BlockedMatrix::tile_ptr(int64_t tr, int64_t tc) {
    if (!valid() || tr < 0 || tr >= spec_.row_tiles || tc < 0 || tc >= spec_.col_tiles) {
        return nullptr;
    }
    return data_ + (tr * spec_.col_tiles + tc) * spec_.tile_elems;
}

Status make_kpanel_layout(int64_t rows, int64_t cols, int64_t k_block,
                          int64_t simd_lanes, size_t cache_line_bytes,
                          KPanelLayout* out) {
    if (!out) return Status::error(StatusCode::InvalidArgument, "null layout output");
    if (rows < 0 || cols < 0) return Status::error(StatusCode::InvalidArgument, "negative dims");
    if (k_block <= 0) return Status::error(StatusCode::InvalidArgument, "k_block must be positive");
    if (simd_lanes <= 0) simd_lanes = 1;
    if (cache_line_bytes < sizeof(float) || !is_power_of_two(cache_line_bytes)) {
        cache_line_bytes = kDefaultCacheLineBytes;
    }
    const int64_t line_elems = static_cast<int64_t>(cache_line_bytes / sizeof(float));
    int64_t stride = k_block;
    if (simd_lanes > 1) stride = static_cast<int64_t>(align_up_u64(
        static_cast<uint64_t>(stride), static_cast<uint64_t>(simd_lanes)));
    if (line_elems > 1) stride = static_cast<int64_t>(align_up_u64(
        static_cast<uint64_t>(stride), static_cast<uint64_t>(line_elems)));
    KPanelLayout layout;
    layout.rows = rows;
    layout.cols = cols;
    layout.k_block = k_block;
    layout.k_panel_stride = stride;
    layout.panel_count = cols == 0 ? 0 : (cols + k_block - 1) / k_block;
    if (!checked_mul(rows, stride, layout.panel_elems) ||
        !checked_mul(layout.panel_elems, layout.panel_count, layout.total_elems)) {
        return Status::error(StatusCode::OutOfBounds, "K-panel layout overflow");
    }
    *out = layout;
    return Status::success();
}

Status validate_kpanel_layout(const KPanelLayout& layout, std::string* error) {
    auto fail = [&](const char* msg) {
        if (error) *error = msg;
        return Status::error(StatusCode::InvalidArgument, msg);
    };
    if (layout.rows < 0 || layout.cols < 0) return fail("negative dimensions");
    if (layout.k_block <= 0 || layout.k_panel_stride < layout.k_block) {
        return fail("invalid K-panel block/stride");
    }
    const int64_t expected_panels =
        layout.cols == 0 ? 0 : (layout.cols + layout.k_block - 1) / layout.k_block;
    if (layout.panel_count != expected_panels) return fail("panel_count mismatch");
    int64_t pe = 0, total = 0;
    if (!checked_mul(layout.rows, layout.k_panel_stride, pe)) return fail("panel overflow");
    if (!checked_mul(pe, layout.panel_count, total)) return fail("total overflow");
    if (layout.panel_elems != pe || layout.total_elems != total) {
        return fail("inconsistent panel metadata");
    }
    return Status::success();
}

Status pack_kpanels_f32(const float* src, int64_t src_ld, int64_t rows,
                        int64_t cols, const KPanelLayout& layout, float* out,
                        size_t out_elems) {
    if (validate_kpanel_layout(layout).code != StatusCode::Ok) {
        return Status::error(StatusCode::InvalidArgument, "invalid K-panel layout");
    }
    if (rows != layout.rows || cols != layout.cols) {
        return Status::error(StatusCode::ShapeMismatch, "shape mismatch for K-panel pack");
    }
    if ((src == nullptr || out == nullptr) && layout.total_elems != 0) {
        return Status::error(StatusCode::InvalidArgument, "null buffer");
    }
    if (layout.total_elems < 0 || static_cast<uint64_t>(layout.total_elems) > out_elems) {
        return Status::error(StatusCode::OutOfBounds, "output buffer too small");
    }
    if (src_ld < cols && rows > 0) {
        return Status::error(StatusCode::InvalidArgument, "src_ld < cols");
    }
    if (layout.total_elems > 0) {
        std::memset(out, 0,
                    static_cast<size_t>(layout.total_elems) * sizeof(float));
    }
    for (int64_t n = 0; n < rows; ++n) {
        for (int64_t k = 0; k < cols; ++k) {
            const int64_t dst = layout.offset(n, k);
            out[dst] = src[n * src_ld + k];
        }
    }
    return Status::success();
}

Status unpack_kpanels_f32(const float* panels, const KPanelLayout& layout,
                          float* dst, int64_t dst_ld) {
    if (validate_kpanel_layout(layout).code != StatusCode::Ok) {
        return Status::error(StatusCode::InvalidArgument, "invalid K-panel layout");
    }
    if ((panels == nullptr || dst == nullptr) && layout.total_elems != 0) {
        return Status::error(StatusCode::InvalidArgument, "null buffer");
    }
    if (dst_ld < layout.cols && layout.rows > 0) {
        return Status::error(StatusCode::InvalidArgument, "dst_ld < cols");
    }
    for (int64_t n = 0; n < layout.rows; ++n) {
        for (int64_t k = 0; k < layout.cols; ++k) {
            dst[n * dst_ld + k] = panels[layout.offset(n, k)];
        }
    }
    return Status::success();
}

Status pack_kpanels_i8(const int8_t* src, int64_t src_ld, int64_t rows,
                       int64_t cols, const KPanelLayout& layout, int8_t* out,
                       size_t out_elems) {
    if (validate_kpanel_layout(layout).code != StatusCode::Ok) {
        return Status::error(StatusCode::InvalidArgument, "invalid K-panel layout");
    }
    if (rows != layout.rows || cols != layout.cols) {
        return Status::error(StatusCode::ShapeMismatch, "shape mismatch for K-panel pack");
    }
    if ((src == nullptr || out == nullptr) && layout.total_elems != 0) {
        return Status::error(StatusCode::InvalidArgument, "null buffer");
    }
    if (layout.total_elems < 0 || static_cast<uint64_t>(layout.total_elems) > out_elems) {
        return Status::error(StatusCode::OutOfBounds, "output buffer too small");
    }
    if (src_ld < cols && rows > 0) {
        return Status::error(StatusCode::InvalidArgument, "src_ld < cols");
    }
    if (layout.total_elems > 0) {
        std::memset(out, 0, static_cast<size_t>(layout.total_elems));
    }
    for (int64_t n = 0; n < rows; ++n) {
        for (int64_t k = 0; k < cols; ++k) {
            out[layout.offset(n, k)] = src[n * src_ld + k];
        }
    }
    return Status::success();
}

void choose_gemm_block_sizes(int64_t m, int64_t n, int64_t k,
                             size_t elem_bytes, size_t cache_line_bytes,
                             size_t l2_budget_bytes, int64_t* block_m,
                             int64_t* block_n, int64_t* block_k) {
    if (elem_bytes == 0) elem_bytes = sizeof(float);
    if (cache_line_bytes < elem_bytes || !is_power_of_two(cache_line_bytes)) {
        cache_line_bytes = kDefaultCacheLineBytes;
    }
    if (l2_budget_bytes < 4096) l2_budget_bytes = kDefaultL2Bytes;
    const int64_t line_elems = std::max<int64_t>(
        1, static_cast<int64_t>(cache_line_bytes / elem_bytes));
    const int64_t min_tile = line_elems * 2;

    int64_t bm = std::max<int64_t>(min_tile, 64);
    int64_t bn = std::max<int64_t>(min_tile, 64);
    int64_t bk = std::max<int64_t>(min_tile, 64);

    if (m > 0) {
        bm = std::min<int64_t>(bm, static_cast<int64_t>(align_up_u64(
            static_cast<uint64_t>(std::max<int64_t>(1, m)),
            static_cast<uint64_t>(min_tile))));
    }
    if (n > 0) {
        bn = std::min<int64_t>(bn, static_cast<int64_t>(align_up_u64(
            static_cast<uint64_t>(std::max<int64_t>(1, n)),
            static_cast<uint64_t>(min_tile))));
    }
    if (k > 0) {
        bk = std::min<int64_t>(bk, static_cast<int64_t>(align_up_u64(
            static_cast<uint64_t>(std::max<int64_t>(1, k)),
            static_cast<uint64_t>(line_elems))));
    }

    // Shrink K block until one A tile (bm x bk) plus one B tile (bn x bk)
    // fits in the L2 budget. Minimum is one cache-line multiple.
    const uint64_t budget = l2_budget_bytes;
    auto bytes_for = [&](int64_t b_m, int64_t b_n, int64_t b_k) -> uint64_t {
        const uint64_t elems = static_cast<uint64_t>(b_m + b_n) *
                               static_cast<uint64_t>(b_k);
        if (elems > budget / elem_bytes) return budget + 1;
        return elems * elem_bytes;
    };
    while (bk > min_tile && bytes_for(bm, bn, bk) > budget) {
        bk = std::max<int64_t>(min_tile, bk / 2);
        bk = static_cast<int64_t>(align_up_u64(static_cast<uint64_t>(bk),
                                               static_cast<uint64_t>(line_elems)));
    }
    while (bm > min_tile || bn > min_tile) {
        if (bytes_for(bm, bn, bk) <= budget) break;
        if (bm >= bn && bm > min_tile) {
            bm = std::max<int64_t>(min_tile, bm / 2);
            bm = static_cast<int64_t>(align_up_u64(static_cast<uint64_t>(bm),
                                                   static_cast<uint64_t>(min_tile)));
        } else if (bn > min_tile) {
            bn = std::max<int64_t>(min_tile, bn / 2);
            bn = static_cast<int64_t>(align_up_u64(static_cast<uint64_t>(bn),
                                                   static_cast<uint64_t>(min_tile)));
        } else {
            break;
        }
    }
    if (block_m) *block_m = bm;
    if (block_n) *block_n = bn;
    if (block_k) *block_k = bk;
}

}  // namespace kernels
}  // namespace qwan
