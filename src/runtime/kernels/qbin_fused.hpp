// qbin v3 fused-kernel metadata (section 156, FusedKernels).
//
// Payload layout (little-endian, exact fixed records, no implicit padding):
//   FusedKernelsHeader  48 bytes
//   FusedKernelDesc[N] 128 bytes each
// The section payload starts at a 64-byte aligned file offset; every field is
// naturally aligned for its width. `header.kernel_count` must equal N and the
// payload size must equal 48 + 128 * N. All multi-byte fields are serialized
// explicitly little-endian so host endianness never affects the bytes.
#pragma once

#include <cstddef>
#include <cstdint>
#include <string>
#include <vector>

#include "attention_fused.hpp"
#include "common.hpp"
#include "fused_kernels.hpp"
#include "simd.hpp"

namespace qwan {
namespace kernels {

constexpr uint32_t kQbinSectionKernelSelectionHints = 155;
constexpr uint32_t kQbinSectionFusedKernels = 156;
constexpr uint32_t kQbinSectionOffloadMap = 157;

constexpr uint32_t kFusedKernelsPayloadVersion = 1;
constexpr uint32_t kFusedKernelsHeaderSize = 48;
constexpr uint32_t kFusedKernelDescSize = 128;

// Section payload header flags.
enum FusedKernelsHeaderFlags : uint32_t {
    kFusedHeaderNone = 0,
    kFusedHeaderSortedById = 1u << 0,
};

// Fused pipeline step bits stored in FusedKernelDesc::pattern.
enum FusedPatternBits : uint32_t {
    kFusedPatternMatMul = 1u << 0,
    kFusedPatternBias = 1u << 1,
    kFusedPatternNorm = 1u << 2,
    kFusedPatternActivation = 1u << 3,
    kFusedPatternResidual = 1u << 4,
    kFusedPatternAttention = 1u << 5,
    kFusedPatternQuantDequant = 1u << 6,
    kFusedPatternSoftmax = 1u << 7,
    kFusedPatternOffload = 1u << 8,
};

// FusedKernelDesc::op_kind values.
enum class FusedOpKind : uint16_t {
    MatMulBiasNormAct = 1,
    QuantMatMulFusion = 2,
    AttentionForward = 3,
    AttentionBackward = 4,
    NormActivation = 5,
    OffloadDispatch = 6,
};

// FusedKernelDesc::layout values.
enum class FusedKernelLayout : uint32_t {
    RowMajor = 0,
    KPanel = 1,
    BlockedTile = 2,
    HeadMajor = 3,
    OffloadBuffers = 4,
};

// FusedKernelDesc::simd_hint values (0 = runtime-selected).
enum FusedSimdHint : uint32_t {
    kFusedSimdAuto = 0,
    kFusedSimdScalar = 1,
    kFusedSimdNeon = 2,
    kFusedSimdAvx2 = 3,
};

// FusedKernelDesc::flags bits.
enum FusedKernelFlags : uint16_t {
    kFusedKernelNone = 0,
    kFusedKernelQuantized = 1u << 0,
    kFusedKernelFusedNorm = 1u << 1,
    kFusedKernelFusedActivation = 1u << 2,
    kFusedKernelFusedResidual = 1u << 3,
    kFusedKernelCausal = 1u << 4,
    kFusedKernelGqa = 1u << 5,
    kFusedKernelOffload = 1u << 6,
    kFusedKernelBackward = 1u << 7,
};

struct FusedKernelsHeader {
    char magic[8];  // "QWFK3\0\0\0"
    uint16_t version_major;  // 3
    uint16_t version_minor;  // 0
    uint32_t header_size;   // 48
    uint32_t record_size;   // 128
    uint32_t kernel_count;
    uint32_t flags;
    uint32_t reserved0;     // must be 0
    uint64_t capability_mask;
    uint64_t extension_bits;
};

struct FusedKernelDesc {
    uint32_t kernel_id;
    uint16_t op_kind;
    uint16_t flags;
    uint32_t pattern;
    uint32_t layout;
    uint32_t quant_format;
    uint32_t activation;
    uint32_t norm_kind;
    uint32_t element_type;
    uint32_t simd_hint;
    uint32_t reserved0;  // must be 0
    int64_t m;
    int64_t n;
    int64_t k;
    uint64_t weight_bytes;
    uint64_t activation_bytes;
    uint64_t workspace_bytes;
    uint64_t bandwidth_saved_bytes;
    uint64_t expected_flops;
    uint32_t tile_m;
    uint32_t tile_n;
    uint32_t tile_k;
    uint32_t group_size;
    uint32_t alignment;
    uint32_t descriptor_hash;
};

static_assert(sizeof(FusedKernelsHeader) == kFusedKernelsHeaderSize,
              "FusedKernelsHeader must be 48 bytes");
static_assert(sizeof(FusedKernelDesc) == kFusedKernelDescSize,
              "FusedKernelDesc must be 128 bytes");
static_assert(offsetof(FusedKernelDesc, m) % 8 == 0,
              "int64 desc fields must be 8-byte aligned");

struct FusedKernelTable {
    FusedKernelsHeader header{};
    std::vector<FusedKernelDesc> kernels;
};

uint32_t compute_fused_desc_hash(const FusedKernelDesc& desc);

// Fills header defaults and recomputes descriptor_hash.
FusedKernelTable finalize_fused_kernel_table(FusedKernelTable table);

FusedKernelDesc make_fused_linear_desc(const FusedLinearConfig& cfg,
                                       int64_t m, int64_t n, int64_t k,
                                       uint32_t kernel_id,
                                       ElementType weight_type,
                                       uint32_t weight_bits,
                                       int64_t group_size,
                                       uint32_t simd_hint = kFusedSimdAuto,
                                       uint32_t tile_m = 4,
                                       uint32_t tile_n = 64,
                                       uint32_t tile_k = 64);

FusedKernelDesc make_fused_attention_desc(const FusedAttentionShape& shape,
                                          bool backward, uint32_t kernel_id,
                                          uint32_t simd_hint = kFusedSimdAuto,
                                          uint32_t tile_k = 64);

uint32_t fused_simd_hint_for(SimdLevel level);

Status validate_fused_kernel_table(const FusedKernelTable& table,
                                   std::string* error = nullptr);

Status encode_fused_kernels(const FusedKernelTable& table,
                            std::vector<uint8_t>* out,
                            std::string* error = nullptr);

Status decode_fused_kernels(const uint8_t* data, size_t size,
                            FusedKernelTable* out,
                            std::string* error = nullptr);

uint64_t fused_table_bandwidth_saved(const FusedKernelTable& table);

bool lookup_fused_kernel(const FusedKernelTable& table, uint32_t kernel_id,
                         FusedKernelDesc* out);

}  // namespace kernels
}  // namespace qwan
