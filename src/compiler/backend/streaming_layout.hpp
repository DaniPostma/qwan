// QWAN compiler backend — qbin v3 streaming plan (152), bandwidth hints
// (153), tensor layout (154) and compile-time bandwidth budget report.
#ifndef QWAN_COMPILER_BACKEND_STREAMING_LAYOUT_HPP
#define QWAN_COMPILER_BACKEND_STREAMING_LAYOUT_HPP

#include <array>
#include <cstdint>
#include <vector>

#include "qbin_v3_model.hpp"
#include "qbin_v3_tensors.hpp"

namespace qwan {
namespace compiler {
namespace backend {

struct StreamingEmissionOutput {
    bool emitted = false;
    std::vector<std::uint8_t> payload;
    std::uint32_t entry_count = 0;
    std::uint32_t tensor_count = 0;
    std::uint64_t max_memory_bytes = 0;
    std::uint32_t max_inflight_chunks = 0;
    std::uint32_t queue_depth = 0;
    std::uint32_t plan_crc32c = 0;
};

bool emitV3StreamingPlan(const std::vector<PlacedV3Tensor>& tensors,
                         const std::vector<V3StreamEntry>& explicit_entries,
                         const V3StreamingConfig& config,
                         bool synthesize,
                         Diagnostics& diagnostics,
                         StreamingEmissionOutput& out);

struct BandwidthEmissionOutput {
    bool emitted = false;
    std::vector<std::uint8_t> payload;
    std::uint32_t hint_count = 0;
    std::array<bool, 32> class_present{};
};

bool emitV3BandwidthHints(const std::vector<PlacedV3Tensor>& tensors,
                          const std::vector<V3StreamEntry>& stream_entries,
                          const std::vector<V3BandwidthHint>& explicit_hints,
                          const V3BandwidthConfig& config,
                          bool synthesize,
                          Diagnostics& diagnostics,
                          BandwidthEmissionOutput& out);

struct LayoutEmissionOutput {
    bool emitted = false;
    std::vector<std::uint8_t> payload;
    std::uint32_t chunk_count = 0;
    std::uint32_t tensor_count = 0;
    std::uint32_t storage_section = 33;
};

bool emitV3TensorLayout(const std::vector<PlacedV3Tensor>& tensors,
                        const std::vector<std::uint8_t>& tensor_data_payload,
                        const std::vector<V3TensorLayoutChunk>& explicit_chunks,
                        const V3LayoutConfig& config,
                        bool synthesize,
                        Diagnostics& diagnostics,
                        LayoutEmissionOutput& out);

// Compile-time analytical budget estimator (not a measurement claim).
struct V3LayerBudget {
    std::uint32_t layer_id = 0;
    std::uint64_t weight_bytes_per_token = 0;
    std::uint64_t kv_bytes_per_token = 0;
    std::uint64_t total_bytes_per_token = 0;
};

struct V3BandwidthBudget {
    std::uint64_t total_params = 0;
    std::uint64_t active_params = 0;
    std::uint64_t total_weight_bytes = 0;
    std::uint64_t weight_bytes_per_token = 0;
    std::uint64_t kv_bytes_per_token = 0;
    std::uint64_t shared_bytes_per_token = 0;
    std::uint64_t head_bytes_per_token = 0;
    std::uint64_t total_bytes_per_token = 0;
    std::array<std::uint64_t, 32> weight_bytes_per_token_by_class{};
    std::array<std::uint64_t, 32> total_bytes_per_token_by_class{};
    std::vector<V3LayerBudget> layers;
};

V3BandwidthBudget computeV3BandwidthBudget(const V3EmitterModel& model,
                                           const std::vector<PlacedV3Tensor>& placed);

} // namespace backend
} // namespace compiler
} // namespace qwan

#endif // QWAN_COMPILER_BACKEND_STREAMING_LAYOUT_HPP
