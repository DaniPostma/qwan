// Bandwidth and budget analysis for QWAN IR v2.
//
// Computes per-node and whole-graph weight/activation/KV traffic, active
// parameters (after quant, sparsity, MoE, and early-exit annotations), FLOPs,
// and the modeled token throughput. Summary values flow to the backend as
// metadata (qbin v3 sections 12/17 hints and kernel hints).
#pragma once

#include <cstdint>
#include <string>
#include <vector>

#include "ir_v2.hpp"

namespace qwan {
namespace ir {
namespace v2 {

struct BandwidthConfig {
  double wall_gbs = 40.0;              // platform streaming ceiling
  double efficiency = 0.70;            // achieved fraction of wall
  int64_t context = 1024;              // cached KV length
  int64_t batch = 1;                   // concurrent slots sharing weight reads
  int64_t layers = 0;                  // 0 = infer from graph metadata/nodes
  int64_t hidden = 0;                  // 0 = infer from graph values
  int64_t ffn = 0;
  int64_t num_heads = 0;
  int64_t num_kv_heads = 0;
  int64_t head_dim = 0;
  double kv_bits = 16.0;
  int64_t vocab = 0;
  bool include_attention_flops = true;
  bool use_attention_estimate = true;
  double activation_workspace_bytes = 0.0;  // 0 = derive from graph values
  double activation_fallback_bytes = 50000.0;
  double spec_tokens_per_verify = 1.0;
  double target_tokens_per_second = 1000.0;
  double compute_capability_gflops = 60.0;
  double memory_cap_bytes = 0.0;  // 0 = skip residency check
  double memory_safety_factor = 0.85;
};

struct NodeBandwidth {
  NodeId node = kInvalidNode;
  std::string op;
  double params = 0.0;           // total logical parameters of operands
  double active_params = 0.0;    // after MoE/sparsity/early-exit
  double weight_bytes = 0.0;     // effective bytes after quant/sparse/exit
  double dense_weight_bytes = 0.0;
  double activation_bytes = 0.0;
  double flops = 0.0;
  double active_fraction = 1.0;
  double effective_bits = 0.0;
  bool sparse = false;
  bool moe = false;
  bool early_exit = false;
  std::string quant_scheme;
};

struct BandwidthAnalysis {
  double total_params = 0.0;
  double active_params = 0.0;
  double dense_weight_bytes = 0.0;
  double weight_bytes = 0.0;
  double activation_bytes = 0.0;
  double kv_bytes = 0.0;
  double step_bytes = 0.0;
  double tokens_per_step = 1.0;
  double bytes_per_token = 0.0;
  double effective_gbs = 0.0;
  double tokens_per_second = 0.0;
  double required_gflops = 0.0;
  double compute_headroom_ratio = 0.0;
  double working_set_bytes = 0.0;
  double effective_weight_bits = 0.0;
  double savings_bytes = 0.0;
  bool compute_feasible = true;
  bool budget_feasible = true;
  bool memory_feasible = true;
  int64_t inferred_layers = 0;
  std::vector<NodeBandwidth> per_node;
  std::vector<Diagnostic> diagnostics;
};

struct QuantBitsInfo {
  double effective_bits = 0.0;  // 0 = unknown / use raw dtype
  std::string scheme;
};

// Parses quant.* attributes attached to a value or node by passes.
QuantBitsInfo parse_quant_attrs(const AttrMap& attrs, const TensorType& type);

// Analyzes the whole graph. Deterministic; no graph mutation.
BandwidthAnalysis analyze_bandwidth(
    const GraphV2& graph, const BandwidthConfig& config = BandwidthConfig());

// Writes summary metadata and per-node bandwidth attrs into the graph.
void apply_bandwidth_metadata(GraphV2& graph,
                              const BandwidthAnalysis& analysis);

// Renders a stable human/debug summary line for reports and logs.
std::string bandwidth_summary(const BandwidthAnalysis& analysis);

}  // namespace v2
}  // namespace ir
}  // namespace qwan
