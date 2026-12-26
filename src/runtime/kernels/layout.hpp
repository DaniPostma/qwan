// Cache-line-aware and blocked memory layouts for fused kernels.
//
// QWAN targets bandwidth-bound decode on 64-byte cache-line machines (x86,
// ARM64). This header provides:
//   - a general tile-blocked matrix layout for f32 tensors;
//   - a K-panel layout for linear weights W[N, K] that keeps a K block of all
//     output rows contiguous for cache-friendly GEMV/GEMM;
//   - block-size selection derived from L1/L2 cache geometry;
//   - explicit byte-accounting helpers used by the planner and qbin metadata.
#pragma once

#include <cstddef>
#include <cstdint>

#include "common.hpp"

namespace qwan {
namespace kernels {

constexpr size_t kDefaultCacheLineBytes = 64;
constexpr size_t kDefaultL1Bytes = 32 * 1024;
constexpr size_t kDefaultL2Bytes = 256 * 1024;

struct BlockedLayoutSpec {
    int64_t rows = 0;
    int64_t cols = 0;
    int64_t block_rows = 64;
    int64_t block_cols = 64;
    int64_t tile_col_stride = 64;  // padded cols per tile, >= block_cols
    int64_t row_tiles = 0;
    int64_t col_tiles = 0;
    int64_t padded_rows = 0;
    int64_t padded_cols = 0;
    int64_t tile_elems = 0;
    int64_t total_elems = 0;
};

Status validate_blocked_layout(const BlockedLayoutSpec& spec,
                               std::string* error = nullptr);

BlockedLayoutSpec make_blocked_layout(int64_t rows, int64_t cols,
                                      int64_t block_rows, int64_t block_cols,
                                      size_t cache_line_bytes = kDefaultCacheLineBytes);

// Row-major tile-blocked matrix: tiles are stored tile-row-major, each tile
// contiguous with `tile_col_stride` floats per tile row; edge padding is
// zero-filled on pack. Storage is 64-byte aligned.
class BlockedMatrix {
public:
    BlockedMatrix() = default;
    BlockedMatrix(const BlockedMatrix&) = delete;
    BlockedMatrix& operator=(const BlockedMatrix&) = delete;
    BlockedMatrix(BlockedMatrix&&) noexcept = default;
    BlockedMatrix& operator=(BlockedMatrix&&) noexcept = default;

    Status allocate(int64_t rows, int64_t cols, int64_t block_rows,
                    int64_t block_cols,
                    size_t cache_line_bytes = kDefaultCacheLineBytes);

    Status pack(const float* src, int64_t src_ld, int64_t rows, int64_t cols);
    Status unpack(float* dst, int64_t dst_ld) const;

    const BlockedLayoutSpec& layout() const { return spec_; }
    float* data() { return data_; }
    const float* data() const { return data_; }
    size_t bytes() const { return storage_.size(); }
    bool valid() const { return data_ != nullptr; }

    // Element access for validation and small reference operations. Out-of-range
    // returns 0.0f (padding).
    float at(int64_t r, int64_t c) const;
    void set(int64_t r, int64_t c, float value);

    // Tile extent in floats for a given tile, clipped to real matrix bounds.
    int64_t tile_row_extent(int64_t tr) const;
    int64_t tile_col_extent(int64_t tc) const;
    const float* tile_ptr(int64_t tr, int64_t tc) const;
    float* tile_ptr(int64_t tr, int64_t tc);

private:
    BlockedLayoutSpec spec_;
    AlignedBuffer storage_;
    float* data_ = nullptr;
};

// K-panel weight layout for W[N, K] row-major:
//   offset(panel, n, k_in_panel) =
//       panel * panel_elems + n * k_panel_stride + k_in_panel
// where panel = k / k_block and k_in_panel = k % k_block.
// Each panel stores all output rows for one K block, zero-padded to
// k_panel_stride (a multiple of SIMD lanes and cache-line elements where
// possible). This gives sequential streaming for decode GEMV and allows a
// k_block x tileN sub-block to fit in L1 for GEMM.
struct KPanelLayout {
    int64_t rows = 0;  // N
    int64_t cols = 0;  // K
    int64_t k_block = 64;
    int64_t k_panel_stride = 64;
    int64_t panel_count = 0;
    int64_t panel_elems = 0;
    int64_t total_elems = 0;

    int64_t offset(int64_t n, int64_t k) const {
        const int64_t panel = k / k_block;
        const int64_t kin = k % k_block;
        return panel * panel_elems + n * k_panel_stride + kin;
    }
};

Status make_kpanel_layout(int64_t rows, int64_t cols, int64_t k_block,
                          int64_t simd_lanes, size_t cache_line_bytes,
                          KPanelLayout* out);

Status validate_kpanel_layout(const KPanelLayout& layout,
                              std::string* error = nullptr);

// Pack/unpack f32 weights into/from K-panel layout. `out` must hold at least
// layout.total_elems floats and be aligned to cache_line_bytes when possible.
Status pack_kpanels_f32(const float* src, int64_t src_ld, int64_t rows,
                        int64_t cols, const KPanelLayout& layout, float* out,
                        size_t out_elems);
Status unpack_kpanels_f32(const float* panels, const KPanelLayout& layout,
                          float* dst, int64_t dst_ld);

// Same pack for int8 weights, used by quantized GEMM prefetch paths. Values
// are copied verbatim; padding bytes are zero.
Status pack_kpanels_i8(const int8_t* src, int64_t src_ld, int64_t rows,
                       int64_t cols, const KPanelLayout& layout, int8_t* out,
                       size_t out_elems);

// Choose square-ish tile sizes that keep an A tile (block_rows x block_cols)
// and a B tile inside `l2_budget_bytes` while making block_cols a multiple of
// cache-line elements. Inputs are validated and clamped to reasonable minimums.
void choose_gemm_block_sizes(int64_t m, int64_t n, int64_t k,
                             size_t elem_bytes, size_t cache_line_bytes,
                             size_t l2_budget_bytes, int64_t* block_m,
                             int64_t* block_n, int64_t* block_k);

// True when `ptr` is aligned to `alignment` (must be power of two).
inline bool is_aligned_ptr(const void* ptr, size_t alignment) {
    return (reinterpret_cast<uintptr_t>(ptr) & (alignment - 1)) == 0;
}

}  // namespace kernels
}  // namespace qwan
