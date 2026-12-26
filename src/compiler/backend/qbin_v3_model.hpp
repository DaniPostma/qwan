// QWAN compiler backend — qbin v3 emitter input model and build API types.
//
// The v3 model carries the v2 graph/metadata types plus explicit descriptors
// for v3 features. Writers normalize these descriptors deterministically into
// the section layouts fixed by docs/spec/qbin-v3.md.
#ifndef QWAN_COMPILER_BACKEND_QBIN_V3_MODEL_HPP
#define QWAN_COMPILER_BACKEND_QBIN_V3_MODEL_HPP

#include <array>
#include <cstdint>
#include <functional>
#include <string>
#include <utility>
#include <vector>

#include "qbin_v3_types.hpp"
#include "emitter_model.hpp"
#include "backend.hpp"

namespace qwan {
namespace compiler {
namespace backend {

struct V3ModelConfig {
    std::uint16_t flags = 0;
    std::uint32_t model_type = 0;
    std::uint32_t vocab_size = 0;
    std::uint32_t hidden_size = 0;
    std::uint32_t intermediate_size = 0;
    std::uint32_t num_layers = 0;
    std::uint32_t num_heads = 0;
    std::uint32_t num_kv_heads = 0;
    std::uint32_t head_dim = 0;
    std::uint32_t max_position_embeddings = 0;
    std::uint32_t rotary_dim = 0;
    float rope_theta = 10000.0f;
    float rms_norm_eps = 1e-6f;
    float attention_dropout = 0.0f;
    float initializer_range = 0.02f;
    std::uint32_t bos_token_id = 0;
    std::uint32_t eos_token_id = 0;
    std::uint32_t pad_token_id = 0;
    std::uint32_t unk_token_id = 0;
    std::uint32_t tie_word_embeddings = 0;
    std::uint32_t sliding_window = 0;
    std::uint32_t sliding_window_pattern = 0;
    std::uint32_t num_experts = 0;
    std::uint32_t num_experts_per_tok = 0;
    std::uint32_t default_quant_scheme = 0;
    std::uint32_t norm_version = 0;
};

struct V3ModelSpec {
    bool present = false;
    std::uint16_t flags = 0; // bit0 normalized
    std::uint32_t language_version = 1;
    std::string content;
};

struct V3Tensor {
    std::string name;
    std::vector<std::uint64_t> shape;
    std::uint16_t dtype = kV3DtypeF32;
    std::uint16_t layout = 0;

    std::uint8_t quant_scheme = kV3QuantNone;
    std::uint8_t quant_axis = 0;
    std::uint8_t scale_format = kV3ScaleF32;
    std::uint8_t zero_format = kV3ZeroNone;
    std::uint16_t codec_flags = 0;
    std::uint32_t quant_group_size = 0;

    std::uint8_t storage_flags = 0;
    std::uint32_t sparse_entry = UINT32_MAX;
    std::uint64_t storage_stride = 0;

    std::uint32_t bandwidth_class = 0;
    std::uint32_t prefetch_priority = UINT32_MAX;
    std::uint32_t min_chunk_bytes = 0;
    std::uint32_t max_chunk_bytes = 0;
    std::uint64_t stream_order = UINT64_MAX;
    std::uint32_t expert_id = UINT32_MAX;
    std::uint32_t moe_layer_id = UINT32_MAX;

    std::vector<float> values;
    std::vector<std::uint8_t> raw_data;

    // Optional explicit quantization parameters. If a field is left empty the
    // emitter derives deterministic parameters from `values` (or reports an
    // error for raw_data).
    std::vector<float> explicit_scales;
    std::vector<std::int32_t> explicit_zero_points;
    std::vector<std::uint8_t> explicit_scale_bytes;
    std::vector<std::uint8_t> explicit_zero_bytes;
};

// Sparse tensor descriptor (sections 34-36).
struct V3SparseTensor {
    std::string name;
    std::vector<std::uint64_t> shape; // dense shape, rank 2..8
    std::uint16_t dtype = kV3DtypeI8;
    std::uint8_t format = 0;       // 0 COO, 1 CSR, 2 CSC, 3 BLOCK_COO
    std::uint16_t flags = 0;       // bit0 sorted, bit1 unique, bit2 canonical, bit3 explicit_zeros
    std::uint8_t index_width = 4;  // 1, 2, 4, 8
    std::uint32_t block_dim0 = 0;
    std::uint32_t block_dim1 = 0;
    std::uint64_t nnz = 0;
    std::vector<std::uint8_t> index_bytes;
    std::vector<std::uint8_t> value_bytes;
};

struct V3MoELayer {
    std::uint32_t layer_id = 0;
    std::uint32_t router_tensor = UINT32_MAX;
    std::uint32_t expert_count = 0;
    std::uint32_t shared_tensor = UINT32_MAX;
    std::uint32_t top_k = 0;
    std::uint32_t activation_op = 0;
    std::uint32_t flags = 0;
};

struct V3MoEExpert {
    std::uint32_t expert_id = 0;
    std::uint32_t layer_id = 0;
    std::uint32_t local_index = 0;
    std::uint32_t w1_tensor = UINT32_MAX;
    std::uint32_t w2_tensor = UINT32_MAX;
    std::uint32_t w3_tensor = UINT32_MAX;
    std::uint32_t bias_tensor = UINT32_MAX;
    std::uint32_t flags = 0;
};

struct V3MoETensorMap {
    std::uint32_t expert_id = 0;
    std::uint32_t slot = 0;
    std::uint32_t tensor_id = 0;
    std::uint32_t tensor_section = 33;
    std::uint64_t data_offset = 0;
    std::uint32_t flags = 0;
};

struct V3MoEConfig {
    bool enabled = false;
    std::uint16_t flags = 0x0001u; // bit0 topk_enabled MUST 1
    float capacity_factor = 1.25f;
    float aux_loss_coeff = 0.0f;
    float jitter_eps = 0.0f;
    std::uint32_t router_dtype = kV3DtypeF32;
    std::uint32_t hidden_size = 0;
    std::uint32_t expert_hidden_size = 0;
    std::uint32_t max_tokens_per_expert = 0;
    std::uint32_t shared_expert_count = 0;
    std::uint32_t norm_topk_prob = 0;
    std::uint32_t top_k = 1;
    // Optional synthesis hints when explicit tables are empty.
    std::uint32_t layer_count = 0;
    std::uint32_t experts_per_layer = 0;

    std::vector<V3MoELayer> layers;
    std::vector<V3MoEExpert> experts;
    std::vector<V3MoETensorMap> tensor_map;
};

struct V3AdapterTarget {
    std::uint32_t tensor_id = 0;
    std::uint32_t slot = 0; // emission sort key only (not serialized)
    std::uint16_t rank = 0;
    std::uint16_t flags = 0;
    float alpha = 0.0f;
    std::uint8_t dtype = 0;
    std::uint8_t quant_scheme = 0;
    std::uint8_t scale_format = 0;
    std::uint8_t zero_format = 0;
    std::uint32_t quant_group_size = 0;
    std::vector<std::uint8_t> a_data;
    std::vector<std::uint8_t> b_data;
    std::vector<std::uint8_t> scales_data;
    std::vector<std::uint8_t> zp_data;
};

struct V3Adapter {
    std::string name;
    std::uint16_t kind = 0; // 0 lora, 1 qlora, 2 prefix, 3 control_vector, 4 embedding_patch, 5 custom
    std::uint16_t flags = 0; // bit0 active, bit1 frozen, bit2 mergeable, bit3 has_quant_scales, bit4 per_expert
    std::uint16_t rank = 0;
    float alpha = 0.0f;
    float dropout = 0.0f;
    std::uint8_t quant_scheme = 0;
    std::uint8_t dtype = 0;
    std::uint8_t scale_format = 0;
    std::uint8_t zero_format = 0;
    std::uint32_t quant_group_size = 0;
    std::vector<V3AdapterTarget> targets;
    // Optional raw override for a pre-serialized adapter region. When empty
    // the emitter lays out targets and patches itself.
    std::vector<std::uint8_t> data;
};

struct V3AdapterEmissionHooks {
    std::function<bool(V3Adapter& adapter, Diagnostics& diagnostics)> prepare;
    std::function<void(const V3Adapter& adapter, std::uint64_t offset,
                       std::uint64_t size, Diagnostics& diagnostics)> placed;
};

struct V3FusedKernel {
    std::string name;
    std::uint16_t kind = 0;
    std::uint16_t flags = 0;
    std::uint32_t node_off = 0;
    std::uint32_t node_count = 0;
    std::uint32_t op_id = 0;
    std::uint32_t backend_id = 0;
    std::uint32_t input_count = 1;
    std::uint32_t output_count = 1;
    std::uint32_t max_tokens = 0;
    std::uint64_t workspace_bytes = 0;
    std::uint32_t min_batch = 0;
    std::uint32_t expected_launch_count = 0;
    std::string arch_str;
    std::string variant_str;
    // Optional helpers: original graph node indices. When node_count == 0 and
    // this is non-empty the emitter resolves the contiguous topo slice.
    std::vector<std::uint32_t> original_node_ids;
};

struct V3KernelHint {
    std::uint32_t op_id = 0;
    std::uint32_t node_kind = 0;
    std::string key;
    std::string value;
    std::uint32_t tensor_id = UINT32_MAX;
    std::uint32_t layer_id = UINT32_MAX;
    std::uint32_t expert_id = UINT32_MAX;
    std::uint32_t flags = 0;
    std::uint32_t backend_id = 0;
    std::string variant;
    std::uint32_t tile_m = 0;
    std::uint32_t tile_n = 0;
    std::uint32_t tile_k = 0;
    std::uint32_t workgroup_size = 0;
    std::uint32_t occupancy_target = 0;
    std::uint32_t priority = 0;
};

struct V3StreamEntry {
    std::uint64_t stream_order = 0;
    std::uint32_t tensor_id = 0;
    std::uint32_t priority = UINT32_MAX;
    std::uint32_t chunk_bytes = 0;
    std::uint32_t queue_depth = 0;
    std::uint32_t layer_id = UINT32_MAX;
    std::uint32_t expert_id = UINT32_MAX;
    std::uint32_t flags = 0;
    std::uint64_t estimated_bytes = 0;
    std::uint32_t bandwidth_class = 0;
    std::uint64_t data_offset = 0;
    std::uint64_t data_size = 0;
    std::uint32_t min_chunk_bytes = 0;
    std::uint32_t max_chunk_bytes = 0;
};

struct V3BandwidthHint {
    std::uint32_t class_id = 0; // 1..31
    std::uint32_t flags = 0;
    std::uint64_t bytes_per_sec = 0;
    std::uint32_t latency_ns = 0;
    std::uint32_t alignment = 0;
    std::uint64_t read_bytes_per_sec = 0;
    std::uint64_t write_bytes_per_sec = 0;
    // Report-only budget values (not serialized).
    std::uint64_t weight_bytes_per_token = 0;
    std::uint64_t kv_bytes_per_token = 0;
    std::uint64_t total_bytes_per_token = 0;
    std::uint64_t shared_bytes_per_token = 0;
};

struct V3OffloadEntry {
    std::uint32_t tensor_id = 0;
    std::uint32_t layer_id = UINT32_MAX;
    std::uint32_t expert_id = UINT32_MAX;
    std::uint32_t flags = 0;
    std::uint16_t residency = 4; // auto
    std::uint16_t priority = 0;
    std::uint64_t data_offset = 0;
    std::uint64_t data_size = 0;
    std::uint32_t device_id = 0;
    std::uint32_t bandwidth_class = 0;
    std::uint32_t alignment = 0;
};

struct V3TensorLayoutChunk {
    std::uint32_t tensor_id = 0;
    std::uint32_t chunk_index = 0;
    std::uint32_t layer_id = UINT32_MAX;
    std::uint32_t expert_id = UINT32_MAX;
    std::uint32_t section_id = 0; // 0 -> storage_section default (33)
    std::uint64_t data_offset = 0;
    std::uint64_t data_size = 0;
    std::uint64_t tensor_offset = 0;
    std::uint32_t crc32c = 0;
    std::uint32_t flags = 0;
};

struct V3GraphNodeExtra {
    std::uint16_t flags = 0;
    std::string tensor_name;
    std::uint32_t tensor_id = UINT32_MAX;
    std::uint32_t subgraph_id = UINT32_MAX;
    std::uint32_t kernel_hint_index = UINT32_MAX;
};

struct V3StreamingConfig {
    std::uint16_t flags = 0;
    std::uint64_t max_memory_bytes = 0;
    std::uint32_t max_inflight_chunks = 1;
    std::uint32_t queue_depth = 1;
};

struct V3BandwidthConfig {
    std::uint16_t flags = 0;
    std::uint64_t measured_unix = 0;
    std::uint64_t host_mem_bytes_per_sec = 0;
    std::uint64_t device_mem_bytes_per_sec = 0;
};

struct V3LayoutConfig {
    std::uint16_t flags = 0;
    std::uint32_t storage_section = 33;
};

struct V3KernelConfig {
    std::uint16_t hints_flags = 0;
    std::string target_arch;
    std::string backend;
    std::uint64_t created_unix = 0;
    std::uint16_t fused_flags = 0;
    std::uint16_t offload_flags = 0;
    std::uint32_t device_count = 0;
    std::string offload_target_arch;
    std::uint64_t device_budget_bytes = 0;
    std::uint64_t host_reserved_bytes = 0;
    bool synthesize_fused = false;
};

struct V3EmitterModel {
    std::string created_unix_text;

    std::vector<EmitterMetaEntry> metadata;
    std::vector<V3Tensor> tensors;
    EmitterGraph graph;
    bool has_graph = false;
    std::vector<V3GraphNodeExtra> graph_node_extras;
    std::vector<RawSection> raw_sections;

    bool has_model_config = false;
    V3ModelConfig model_config;
    V3ModelSpec model_spec;

    std::vector<V3SparseTensor> sparse_tensors;
    V3MoEConfig moe;
    std::vector<V3Adapter> adapters;
    std::vector<V3FusedKernel> fused_kernels;
    std::vector<V3KernelHint> kernel_hints;
    std::vector<V3OffloadEntry> offload_entries;
    std::vector<V3StreamEntry> stream_entries;
    std::vector<V3BandwidthHint> bandwidth_hints;
    std::vector<V3TensorLayoutChunk> layout_chunks;

    V3StreamingConfig streaming_config;
    V3BandwidthConfig bandwidth_config;
    V3LayoutConfig layout_config;
    V3KernelConfig kernel_config;
};

struct V3BuildOptions {
    std::string output_path;
    std::string manifest_path;
    std::uint32_t alignment = 64;
    bool determinism = true;
    bool write_file = false;
    std::uint64_t created_unix = 0;
    bool force_created_unix = false;
    bool emit_section_graph = true;
    bool synthesize_streaming_plan = true;
    bool synthesize_bandwidth_hints = true;
    bool synthesize_tensor_layout = true;
    bool synthesize_fused_flag = true;
    std::uint64_t max_memory_bytes = 0;
    std::uint32_t streaming_chunk_align = 64;
    V3AdapterEmissionHooks adapter_hooks;
    bool self_validate = true;
};

struct V3BuildCounts {
    std::uint32_t section_count = 0;
    std::uint32_t metadata_count = 0;
    std::uint32_t string_count = 0;
    std::uint32_t tensor_count = 0;
    std::uint32_t sparse_count = 0;
    std::uint32_t moe_layer_count = 0;
    std::uint32_t moe_expert_count = 0;
    std::uint32_t moe_map_count = 0;
    std::uint32_t adapter_count = 0;
    std::uint32_t fused_kernel_count = 0;
    std::uint32_t kernel_hint_count = 0;
    std::uint32_t stream_entry_count = 0;
    std::uint32_t bandwidth_hint_count = 0;
    std::uint32_t layout_chunk_count = 0;
    std::uint32_t offload_count = 0;
    std::uint32_t graph_node_count = 0;
    std::uint32_t graph_edge_count = 0;
    std::uint32_t graph_attr_count = 0;
    std::uint32_t section_graph_nodes = 0;
    std::uint32_t section_graph_edges = 0;
};

struct V3BudgetSummary {
    std::uint64_t total_params = 0;
    std::uint64_t active_params = 0;
    std::uint64_t total_weight_bytes = 0;
    std::uint64_t weight_bytes_per_token = 0;
    std::uint64_t kv_bytes_per_token = 0;
    std::uint64_t shared_bytes_per_token = 0;
    std::uint64_t head_bytes_per_token = 0;
    std::uint64_t total_bytes_per_token = 0;
    std::uint32_t layer_count = 0;
    std::array<std::uint64_t, 32> weight_bytes_per_token_by_class{};
    std::array<std::uint64_t, 32> total_bytes_per_token_by_class{};
    bool analytical = true;
};

struct V3BuildManifest {
    std::uint32_t format_major = 3;
    std::uint32_t format_minor = 0;
    bool deterministic = true;
    std::uint32_t alignment = 64;
    std::string quantization;
    std::string granularity;
    std::uint64_t created_unix = 0;
    std::uint64_t file_size = 0;
    std::uint64_t footer_offset = 0;
    std::uint64_t first_section_offset = 0;
    std::uint32_t flags = 0;
    std::uint64_t feature_bits = 0;
    std::uint32_t header_crc32c = 0;
    std::uint32_t directory_crc32c = 0;
    std::uint32_t footer_crc32c = 0;
    std::uint32_t file_crc32c = 0;
    std::string build_id;
    std::vector<SectionManifestEntry> sections;
    std::vector<TensorManifestEntry> tensors;
    V3BuildCounts counts;
    V3BudgetSummary budget;
};

struct V3EmitOutput {
    std::vector<std::uint8_t> bytes;
    V3BuildManifest manifest;
};

struct V3BuildResult {
    bool ok = false;
    Diagnostics diagnostics;
    std::vector<std::uint8_t> bytes;
    V3BuildManifest manifest;
    std::string output_path;
    std::string error() const;
};

} // namespace backend
} // namespace compiler
} // namespace qwan

#endif // QWAN_COMPILER_BACKEND_QBIN_V3_MODEL_HPP
