#pragma once

// Integration adapters and builders for qbin v3 tensor stores (A23, Run 3).
//
// Hooks for A24 (graph/kernel binding), A25 (checkpoint streaming export /
// import), and A27/A28 (compiler/emitter): deterministic string pool,
// section blob assembly, container writer, tensor resolver callbacks and a
// bounded zero-copy streaming export sink.

#include <cstddef>
#include <cstdint>
#include <functional>
#include <string>
#include <string_view>
#include <vector>

#include "store_v3.hpp"

namespace qbin {
namespace tensors {
namespace v3 {

// ---------------------------------------------------------------------------
// String pool builder (section 2)
// ---------------------------------------------------------------------------

// Deterministically builds a string pool from `strings`: empty string is
// always ID 0, duplicates are removed, remaining strings are sorted by
// unsigned byte order. `strings_by_id` receives the final ID order.
V3Status build_string_pool_v3(std::vector<std::string> strings,
                              std::vector<uint8_t>& payload,
                              std::vector<std::string>& strings_by_id);

class StringPoolBuilderV3 {
public:
    V3Status add(std::string_view s);
    V3Status build(std::vector<uint8_t>& payload,
                   std::vector<std::string>* strings_by_id = nullptr) const;
    bool lookup(std::string_view s, uint32_t& id) const;

private:
    std::vector<std::string> strings_;
    bool built_ = false;
    std::vector<std::string> sorted_;
};

// ---------------------------------------------------------------------------
// Section blobs and container assembly
// ---------------------------------------------------------------------------

struct SectionBlobV3 {
    uint32_t id = 0;
    uint16_t kind = 0;
    uint16_t flags = 0;
    uint64_t count = 0;
    uint32_t payload_version = 1;
    uint32_t alignment = kMinAlignment;
    std::vector<uint8_t> payload;
};

struct ContainerBuildOptionsV3 {
    bool add_missing_string_pool = true;
    bool add_missing_section_graph = true;
    bool deterministic_build = true;
    bool strict_checksums = true;
    bool complete_section_graph = false;
    uint64_t created_unix = 0;
};

// Adds missing empty Strings (2) and minimal SectionGraph (5) sections,
// validates directory metadata, lays out sections in ascending ID order at
// aligned offsets with zero padding, and emits a valid v3 container.
V3Status build_container_v3(std::vector<SectionBlobV3> blobs,
                            const ContainerBuildOptionsV3& options,
                            std::vector<uint8_t>& out_bytes);

V3Status write_container_file_v3(const std::string& path,
                                 std::vector<SectionBlobV3> blobs,
                                 const ContainerBuildOptionsV3& options);

// Copies every section payload out of an opened store (for repack/import and
// checkpoint export). Payloads are copied; normal runtime access stays
// zero-copy through StoreV3.
V3Status extract_section_blobs_v3(const StoreV3& store,
                                  std::vector<SectionBlobV3>& out_blobs);

// Section builders wrapping the tensor/sparse/MoE/streaming encoders.
V3Status make_tensor_section_blobs_v3(std::vector<TensorRecordV3>& records,
                                      std::vector<SectionBlobV3>& out_blobs,
                                      uint32_t data_section_id = section_id::kTensorData,
                                      uint64_t alignment = 64);
V3Status make_sparse_section_blobs_v3(std::vector<SparseRecordV3>& records,
                                      std::vector<SectionBlobV3>& out_blobs,
                                      uint32_t index_section_id = section_id::kSparseIndexData,
                                      uint32_t value_section_id = section_id::kSparseValueData);
V3Status make_moe_section_blobs_v3(const MoEConfigRecV3& config,
                                   const std::vector<MoELayerRecV3>& layers,
                                   const std::vector<MoEExpertRecV3>& experts,
                                   const std::vector<MoETensorMapRecV3>& maps,
                                   std::vector<SectionBlobV3>& out_blobs);
V3Status make_streaming_plan_blob_v3(const StreamingPlanV3& plan,
                                     const std::vector<TensorDescV3>& descriptors,
                                     std::vector<SectionBlobV3>& out_blobs,
                                     bool compute_crc = true);
V3Status make_bandwidth_hints_blob_v3(const BandwidthHeaderV3& header,
                                      const std::vector<BandwidthHintRecV3>& hints,
                                      std::vector<SectionBlobV3>& out_blobs);
V3Status make_tensor_layout_blob_v3(const TensorLayoutHeaderV3& header,
                                    const std::vector<LayoutChunkRecV3>& chunks,
                                    std::vector<SectionBlobV3>& out_blobs);

// ---------------------------------------------------------------------------
// A24 graph/kernel binding hooks
// ---------------------------------------------------------------------------

struct TensorResolverCallbacksV3 {
    void* ctx = nullptr;
    const TensorDescV3* (*resolve_by_id)(void* ctx, uint32_t tensor_id) = nullptr;
    const TensorDescV3* (*resolve_by_name)(void* ctx, std::string_view name) = nullptr;
    V3Status (*resolve_view_by_id)(void* ctx, uint32_t tensor_id,
                                   TensorViewV3& out) = nullptr;
    V3Status (*resolve_view_by_name)(void* ctx, std::string_view name,
                                     TensorViewV3& out) = nullptr;
};

// Callbacks reference `store`; it must outlive the returned structure and any
// use of the callbacks.
TensorResolverCallbacksV3 make_store_tensor_resolver_v3(const StoreV3& store);

// Kernel dequantization hook. Default implementation calls
// dequantize_record_to_f32 directly on mapped spans (zero-copy input).
struct DequantKernelV3 {
    void* ctx = nullptr;
    V3Status (*run)(void* ctx, const TensorDescV3& desc,
                    const uint8_t* data, uint64_t data_size,
                    const uint8_t* scales, uint64_t scales_size,
                    const uint8_t* zero_points, uint64_t zero_points_size,
                    std::vector<float>& out) = nullptr;
};

DequantKernelV3 default_dequant_kernel_v3();
V3Status invoke_dequant_kernel_v3(const DequantKernelV3& kernel,
                                  const TensorViewV3& view,
                                  std::vector<float>& out);

// ---------------------------------------------------------------------------
// A25 streaming export hooks
// ---------------------------------------------------------------------------

struct StreamChunkSinkV3 {
    void* ctx = nullptr;
    V3Status (*write_chunk)(void* ctx, const ChunkWindowV3& chunk) = nullptr;
};

struct StreamExportStatsV3 {
    uint64_t chunks = 0;
    uint64_t bytes = 0;
    uint64_t entries = 0;
};

// Streams tensor chunks (bounded by StreamingPlanHeader.max_memory_bytes) to
// a sink without materializing whole tensors.
V3Status export_streaming_chunks_v3(const StoreV3& store,
                                    const StreamSynthesisOptions& options,
                                    bool use_explicit_plan,
                                    const StreamChunkSinkV3& sink,
                                    StreamExportStatsV3& stats);

}  // namespace v3
}  // namespace tensors
}  // namespace qbin
