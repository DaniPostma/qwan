// Concrete IR v2 compiler passes.
//
// Six passes are provided, run in deterministic stage order:
//   10 MoE routing        (MoERoutingPass)
//   20 sparsity           (SparsityPass)
//   30 kernel fusion      (KernelFusionPass)
//   40 early-exit place.  (EarlyExitPlacementPass)
//   50 quantization plan  (QuantizationPlanPass)
//   60 layout             (LayoutPass)
// Early-exit runs before quantization/layout so inserted gate values and
// execution-probability annotations are included in the plan and layout.
// Each pass annotates values/nodes with namespaced attributes and writes a
// deterministic textual plan under graph.root.metadata so plans survive
// serialization and flow to the backend/qbin v3 emitter.
#pragma once

#include <cstdint>
#include <map>
#include <memory>
#include <string>
#include <vector>

#include "pass_manager.hpp"

namespace qwan {
namespace ir {
namespace v2 {

// ---------------------------------------------------------------------------
// MoE routing pass
// ---------------------------------------------------------------------------
struct MoERoutingConfig {
  int64_t default_top_k = 2;
  bool normalize_weights = true;
  double capacity_factor = 1.0;
  bool group_by_expert = true;
  bool deterministic = true;
  std::string dispatch_policy = "token_major_stable";
};

class MoERoutingPass : public Pass {
 public:
  explicit MoERoutingPass(MoERoutingConfig config = MoERoutingConfig())
      : config_(config) {}
  std::string name() const override { return "moe_routing"; }
  int stage() const override { return 10; }
  PassResult run(GraphV2& graph, PassContext& context) override;

 private:
  MoERoutingConfig config_;
};

// ---------------------------------------------------------------------------
// Sparsity pass
// ---------------------------------------------------------------------------
struct SparsityConfig {
  // "auto", "unstructured", "2:4", or "block".
  std::string pattern = "auto";
  // Minimum fraction of exact zeros required to mark a tensor sparse.
  double min_sparsity = 0.5;
  int64_t block_rows = 4;
  int64_t block_cols = 4;
  // If true, rewrite eligible linear/matmul consumers to sparse_* ops.
  bool rewrite_consumers = true;
  // 32-bit sparse indices when true, otherwise 16-bit for small tensors.
  bool index32 = false;
  double min_bytes_saved_ratio = 0.05;
};

class SparsityPass : public Pass {
 public:
  explicit SparsityPass(SparsityConfig config = SparsityConfig())
      : config_(config) {}
  std::string name() const override { return "sparsity"; }
  int stage() const override { return 20; }
  PassResult run(GraphV2& graph, PassContext& context) override;

 private:
  SparsityConfig config_;
};

// ---------------------------------------------------------------------------
// Kernel fusion pass
// ---------------------------------------------------------------------------
struct KernelFusionConfig {
  bool enable_matmul_add = true;
  bool enable_linear_activation = true;
  bool enable_add_norm = true;
  bool detect_dequant_linear = true;
  bool detect_attention_block = true;
  bool remove_dead = true;
};

class KernelFusionPass : public Pass {
 public:
  explicit KernelFusionPass(KernelFusionConfig config = KernelFusionConfig())
      : config_(config) {}
  std::string name() const override { return "kernel_fusion"; }
  int stage() const override { return 30; }
  PassResult run(GraphV2& graph, PassContext& context) override;

 private:
  KernelFusionConfig config_;
};

// ---------------------------------------------------------------------------
// Quantization plan pass
// ---------------------------------------------------------------------------
struct QuantizationConfig {
  QuantScheme weight_scheme = QuantScheme::kPerGroupSymmetric;
  uint32_t weight_bits = 4;
  int64_t group_size = 64;
  std::string scale_format = "f32";  // "f32" or "f16"
  std::string zero_format = "none";  // "none", "i8", "i16", "i32"
  bool keep_norms_float = true;
  bool keep_embeddings = false;
  bool keep_lm_head = false;
  // When false, weight_bits < 4 falls back to 4 with a warning.
  bool allow_sub_4bit = false;
  // Per-op overrides (empty = use defaults above).
  std::map<std::string, QuantScheme> op_schemes;
  std::map<std::string, uint32_t> op_bits;
};

struct QuantPlanEntry {
  ValueId value = kInvalidValue;
  std::string name;
  std::string consumer_op;
  bool quantized = false;
  std::string scheme;
  uint32_t scheme_code = 0;
  uint32_t bits = 0;
  int64_t group_size = 0;
  int64_t axis = 0;
  uint32_t scale_bits = 0;
  uint32_t zero_bits = 0;
  double effective_bits = 0.0;
  uint64_t dense_bytes = 0;
  uint64_t quant_bytes = 0;
  bool symmetric = true;
  std::string scale_format;
  std::string zero_format;
};

struct QuantizationPlan {
  std::vector<QuantPlanEntry> entries;
  double total_dense_bytes = 0.0;
  double total_quant_bytes = 0.0;
  double effective_bits = 0.0;
  size_t quantized_count = 0;
  size_t float_count = 0;
};

QuantizationPlan compute_quantization_plan(const GraphV2& graph,
                                           const QuantizationConfig& config);
std::vector<QuantPlanEntry> collect_quant_plan(const GraphV2& graph);

class QuantizationPlanPass : public Pass {
 public:
  explicit QuantizationPlanPass(
      QuantizationConfig config = QuantizationConfig())
      : config_(config) {}
  std::string name() const override { return "quantization_plan"; }
  int stage() const override { return 50; }
  PassResult run(GraphV2& graph, PassContext& context) override;

 private:
  QuantizationConfig config_;
};

// ---------------------------------------------------------------------------
// Layout pass
// ---------------------------------------------------------------------------
struct LayoutConfig {
  std::string default_device = "cpu";
  uint32_t alignment = 64;
  uint32_t weight_alignment = 64;
  bool column_major_weights = false;
  bool slot_reuse = true;
};

struct LayoutEntry {
  ValueId value = kInvalidValue;
  std::string name;
  std::string region;       // "weights" | "activation" | "none"
  std::string layout;       // "row_major" | "column_major"
  int32_t layout_code = 0;  // qbin v3 layout code
  std::string device;
  uint32_t alignment = 64;
  uint64_t offset = 0;
  uint64_t size_bytes = 0;
  int32_t slot = -1;
  bool packed = false;
  bool constant = false;
  bool dynamic_size = false;
  uint32_t bandwidth_class = 0;
  int64_t prefetch_priority = -1;
};

struct LayoutPlan {
  std::vector<LayoutEntry> entries;
  uint64_t weights_bytes = 0;
  uint64_t activation_base = 0;
  uint64_t activation_bytes = 0;
  uint64_t peak_bytes = 0;
  size_t slot_count = 0;
};

LayoutPlan compute_layout_plan(const GraphV2& graph,
                               const LayoutConfig& config);
std::vector<LayoutEntry> collect_layout_plan(const GraphV2& graph);

class LayoutPass : public Pass {
 public:
  explicit LayoutPass(LayoutConfig config = LayoutConfig())
      : config_(config) {}
  std::string name() const override { return "layout"; }
  int stage() const override { return 60; }
  PassResult run(GraphV2& graph, PassContext& context) override;

 private:
  LayoutConfig config_;
};

// ---------------------------------------------------------------------------
// Early-exit placement pass
// ---------------------------------------------------------------------------
struct ExitPointSpec {
  std::string after_node;     // anchor node name (preferred)
  NodeId after_node_id = kInvalidNode;  // used when after_node is empty
  double threshold = 0.5;
  double exit_probability = 0.0;  // expected fraction of tokens exiting here
};

struct EarlyExitConfig {
  std::vector<ExitPointSpec> points;
  bool insert_gates = true;
  bool annotate_downstream_probability = true;
  int64_t total_layers = 0;  // 0 = infer from points or graph metadata
  double default_threshold = 0.5;
  std::string gate_prefix = "early_exit";
};

struct EarlyExitPlanEntry {
  uint32_t index = 0;
  int64_t depth = 0;
  std::string anchor_node;
  NodeId anchor_node_id = kInvalidNode;
  NodeId gate_node = kInvalidNode;
  double threshold = 0.5;
  double exit_probability = 0.0;
  double survival_probability = 1.0;
};

struct EarlyExitPlan {
  std::vector<EarlyExitPlanEntry> entries;
  uint32_t inserted_gates = 0;
  int64_t total_layers = 0;
  double expected_depth = 0.0;
  bool enabled = false;
};

std::vector<EarlyExitPlanEntry> collect_early_exit_plan(const GraphV2& graph);

class EarlyExitPlacementPass : public Pass {
 public:
  explicit EarlyExitPlacementPass(
      EarlyExitConfig config = EarlyExitConfig())
      : config_(config) {}
  std::string name() const override { return "early_exit_placement"; }
  int stage() const override { return 40; }
  PassResult run(GraphV2& graph, PassContext& context) override;

 private:
  EarlyExitConfig config_;
};

// ---------------------------------------------------------------------------
// Fusion records (collected from node attrs after KernelFusionPass)
// ---------------------------------------------------------------------------
struct FusionRecord {
  uint32_t kernel_id = 0;
  std::string pattern;
  std::string kernel_name;
  NodeId node = kInvalidNode;
  std::string node_name;
  std::string op;
  int64_t absorbed_ops = 0;
};

std::vector<FusionRecord> collect_fusion_plan(const GraphV2& graph);

// ---------------------------------------------------------------------------
// Standard pipeline construction
// ---------------------------------------------------------------------------
struct StandardPassOptions {
  MoERoutingConfig moe;
  SparsityConfig sparsity;
  KernelFusionConfig fusion;
  QuantizationConfig quant;
  LayoutConfig layout;
  EarlyExitConfig early_exit;
  PassContext context;
};

// Deterministic stage ordering is enforced by PassManager; passes are added
// here in canonical stage order as well.
PassManager make_standard_pass_manager(
    const StandardPassOptions& options = StandardPassOptions());

}  // namespace v2
}  // namespace ir
}  // namespace qwan
