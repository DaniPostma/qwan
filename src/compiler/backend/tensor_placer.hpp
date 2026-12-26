// QWAN compiler backend — tensor layout, quantization and packing.
#ifndef QWAN_COMPILER_BACKEND_TENSOR_PLACER_HPP
#define QWAN_COMPILER_BACKEND_TENSOR_PLACER_HPP

#include <cstdint>
#include <string>
#include <vector>

#include "backend.hpp"

namespace qwan {
namespace compiler {
namespace backend {

// On-disk TensorDesc fields (qbin v2 section 13.1) plus the tensor name for
// manifest reporting. name_str is assigned by the emitter from the string
// pool before serialization.
struct PlacedTensor {
    std::string name;
    std::uint32_t name_str = 0;

    std::uint16_t dtype = 1;
    std::uint16_t layout = 0;
    std::uint8_t rank = 0;
    std::uint8_t quant_scheme = 0;
    std::uint8_t quant_axis = 0;
    std::uint8_t flags = 0;
    std::uint8_t quant_group_size = 0;

    std::uint64_t dims[8] = {0, 0, 0, 0, 0, 0, 0, 0};
    std::uint64_t elem_count = 0;

    std::uint64_t data_offset = 0;
    std::uint64_t data_size = 0;
    std::uint64_t scales_offset = 0;
    std::uint64_t zero_points_offset = 0;
    std::uint32_t scale_count = 0;
    std::uint32_t zero_point_count = 0;
    std::uint32_t data_crc32c = 0;
};

struct TensorPlacementOutput {
    // Packed payload for section 33 (TensorData).
    std::vector<std::uint8_t> data_payload;
    // Descriptors ordered by ascending tensor name bytes.
    std::vector<PlacedTensor> tensors;
    std::vector<TensorManifestEntry> manifest_tensors;
};

// Assign offsets, quantize where required, and pack all tensors into section
// 33. Returns false and records diagnostics on invalid input.
bool placeTensors(const std::vector<EmitterTensor>& tensors,
                  const BuildOptions& options, Diagnostics& diagnostics,
                  TensorPlacementOutput& out);

// Exposed helpers (also used by graph/attr packing and tests).
double roundHalfEven(double value);
std::uint16_t floatToHalf(float value);

// Deterministic byte-wise (unsigned) string comparison.
bool bytesLess(const std::string& a, const std::string& b);

} // namespace backend
} // namespace compiler
} // namespace qwan

#endif // QWAN_COMPILER_BACKEND_TENSOR_PLACER_HPP
