#ifndef QWAN_RUNTIME_KVCACHE_COMPRESSION_HPP
#define QWAN_RUNTIME_KVCACHE_COMPRESSION_HPP

// Block compression codec for the paged KV cache.
// Supports f32/f16/int8/int4 storage with per-head or per-group scales and
// optional per-(layer, KV, head) low-rank compression of full token blocks.
// Low-rank basis rows and coefficients both use the configured format and
// scale granularity (basis rows are quantized over head_dim).

#include <cstddef>
#include <cstdint>
#include <vector>

#include "types.hpp"

namespace qwan {
namespace runtime {
namespace kvcache {

struct BlockLayout {
    bool low_rank = false;
    std::uint32_t rank = 0;
    std::uint32_t groups_per_vec = 0;
    std::size_t value_bytes_per_vec = 0;
    std::size_t scale_bytes_per_vec = 0;
    std::size_t entry_bytes = 0;          // non-low-rank: token/head entry
    std::size_t coeff_token_stride = 0;   // low-rank: token coeff entry
    std::size_t basis_row_stride = 0;     // low-rank: encoded basis row
    std::size_t basis_row_value_bytes = 0;
    std::size_t basis_row_scale_bytes = 0;
    std::size_t basis_bytes_per_head = 0; // low-rank: r * basis_row_stride
    std::size_t head_stride = 0;          // low-rank: basis + B*coeff
    std::size_t layer_kv_stride = 0;      // stride across K/V within a layer
    std::size_t layer_stride = 0;
    std::size_t block_bytes = 0;
    std::size_t raw_block_bytes = 0;      // f32 uncompressed block equivalent
    std::size_t staging_floats = 0;       // low-rank staging [L][2][B][H][D]
};

class BlockCodec {
public:
    BlockCodec() = default;

    Status initialize(const KvCacheConfig& cfg, BlockLayout* layout_out = nullptr);

    const KvCacheConfig& config() const noexcept { return cfg_; }
    const BlockLayout& layout() const noexcept { return layout_; }
    bool low_rank() const noexcept { return layout_.low_rank; }
    std::size_t block_bytes() const noexcept { return layout_.block_bytes; }
    std::size_t raw_block_bytes() const noexcept {
        return layout_.raw_block_bytes;
    }
    std::size_t staging_floats() const noexcept { return layout_.staging_floats; }

    // keys/values are laid out [L][H][D].  Non-low-rank: encode/decode one
    // token directly into a block.  Low-rank: use staging + compress_staging
    // for full blocks and decode_token()/decompress_to_staging() for reads.
    void encode_token(std::uint8_t* block, std::uint32_t token,
                      const float* keys, const float* values) const;
    void decode_token(const std::uint8_t* block, std::uint32_t token,
                      float* keys, float* values) const;

    void write_staging_token(float* staging, std::uint32_t token,
                             const float* keys, const float* values) const;
    void compress_staging(const float* staging, std::uint8_t* block) const;
    void decompress_to_staging(const std::uint8_t* block, std::uint32_t filled,
                               float* staging) const;

    // Exposed deterministic numeric helpers (used by serialization/tests).
    static std::uint16_t float_to_f16(float v) noexcept;
    static float f16_to_float(std::uint16_t h) noexcept;

private:
    KvCacheConfig cfg_;
    BlockLayout layout_;
};

// Deterministic truncated SVD (Gram matrix + Jacobi eigensolver) of a
// [rows, cols] row-major matrix.  Produces basis [rank, cols] and coefficients
// [rows, rank] in float32.  Exposed for diagnostics and reuse.
void low_rank_factorize(const float* matrix, std::uint32_t rows,
                        std::uint32_t cols, std::uint32_t rank,
                        std::vector<float>& basis,
                        std::vector<float>& coeffs);

}  // namespace kvcache
}  // namespace runtime
}  // namespace qwan

#endif  // QWAN_RUNTIME_KVCACHE_COMPRESSION_HPP
