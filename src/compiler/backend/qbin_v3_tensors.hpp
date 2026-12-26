// QWAN compiler backend — qbin v3 tensor packing and TensorDirectory (32) /
// TensorData (33) assembly.
#ifndef QWAN_COMPILER_BACKEND_QBIN_V3_TENSORS_HPP
#define QWAN_COMPILER_BACKEND_QBIN_V3_TENSORS_HPP

#include <cstdint>
#include <string>
#include <vector>

#include "qbin_v3_model.hpp"

namespace qwan {
namespace compiler {
namespace backend {

struct PlacedV3Tensor {
    std::string name;
    std::uint32_t name_str = 0;

    std::uint16_t dtype = kV3DtypeF32;
    std::uint16_t layout = 0;
    std::uint8_t rank = 0;
    std::uint8_t quant_scheme = kV3QuantNone;
    std::uint8_t quant_axis = 0;
    std::uint8_t storage_flags = 0;
    std::uint32_t quant_group_size = 0;
    std::uint8_t scale_format = kV3ScaleF32;
    std::uint8_t zero_format = kV3ZeroNone;
    std::uint16_t codec_flags = 0;

    std::uint32_t tensor_id = 0;
    std::uint32_t data_section = 0;
    std::uint32_t scales_section = 0;
    std::uint32_t zero_points_section = 0;
    std::uint32_t sparse_entry = UINT32_MAX;

    std::uint64_t dims[8] = {0, 0, 0, 0, 0, 0, 0, 0};
    std::uint64_t elem_count = 0;

    std::uint64_t data_offset = 0;
    std::uint64_t data_size = 0;
    std::uint64_t scales_offset = 0;
    std::uint64_t scales_size = 0;
    std::uint64_t zero_points_offset = 0;
    std::uint64_t zero_points_size = 0;
    std::uint64_t storage_stride = 0;

    std::uint32_t scale_count = 0;
    std::uint32_t zero_count = 0;

    std::uint32_t bandwidth_class = 0;
    std::uint32_t prefetch_priority = UINT32_MAX;
    std::uint32_t min_chunk_bytes = 0;
    std::uint32_t max_chunk_bytes = 0;
    std::uint64_t stream_order = UINT64_MAX;

    std::uint32_t data_crc32c = 0;
    std::uint32_t scales_crc32c = 0;
    std::uint32_t zp_crc32c = 0;
    std::uint32_t expert_id = UINT32_MAX;
    std::uint32_t moe_layer_id = UINT32_MAX;

    std::vector<float> explicit_scales;
    std::vector<std::int32_t> explicit_zero_points;
    std::vector<std::uint8_t> explicit_scale_bytes;
    std::vector<std::uint8_t> explicit_zero_bytes;
};

struct V3TensorPlacementOutput {
    std::vector<std::uint8_t> dir_payload;  // section 32
    std::vector<std::uint8_t> data_payload; // section 33
    std::vector<PlacedV3Tensor> tensors;    // sorted by ascending name bytes
    std::vector<TensorManifestEntry> manifest_tensors;
};

// Pack and place all dense/sparse-view tensors into sections 32 (pv2) / 33
// (pv2). `sparse_count` is the number of entries in SparseDirectory (34) and is
// used to validate sparse_entry references. `default_alignment` must be a power
// of two in [64, 2^20].
bool placeV3Tensors(const std::vector<V3Tensor>& tensors,
                    std::uint32_t sparse_count,
                    std::uint32_t default_alignment,
                    Diagnostics& diagnostics, StringInterner& interner,
                    V3TensorPlacementOutput& out);

// Serialize the pv2 TensorDirectory payload from placed descriptors.
bool buildV3TensorDirectoryPayload(const std::vector<PlacedV3Tensor>& tensors,
                                   std::vector<std::uint8_t>& payload,
                                   Diagnostics& diagnostics);

// Effective bits/parameter for a descriptor (including scale/zero overhead).
double effectiveTensorBitsPerParam(const V3Tensor& tensor);

} // namespace backend
} // namespace compiler
} // namespace qwan

#endif // QWAN_COMPILER_BACKEND_QBIN_V3_TENSORS_HPP
