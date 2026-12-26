// QWAN Compiler IR v2.
//
// Extends the Run 1 neural IR with subgraphs, v2 op declarations (MoE,
// sparse, early-exit, fused, quantization), shape/dtype inference and full
// validation. Reuses the Run 1 value/node/attribute/constant primitives so a
// v2 graph is directly consumable by existing serializers and backends.
#pragma once

#include <cstddef>
#include <cstdint>
#include <map>
#include <string>
#include <utility>
#include <vector>

#include "ir.hpp"

namespace qwan {
namespace ir {
namespace v2 {

using ::qwan::ir::AttrMap;
using ::qwan::ir::AttrValue;
using ::qwan::ir::ConstantEntry;
using ::qwan::ir::ConstantPool;
using ::qwan::ir::Diagnostic;
using ::qwan::ir::DType;
using ::qwan::ir::IRGraph;
using ::qwan::ir::IRNode;
using ::qwan::ir::IRValue;
using ::qwan::ir::NodeId;
using ::qwan::ir::OpInfo;
using ::qwan::ir::SourceLoc;
using ::qwan::ir::TensorType;
using ::qwan::ir::ValueId;
using ::qwan::ir::kInvalidNode;
using ::qwan::ir::kInvalidValue;

// Quantization scheme codes are the normative qbin v3 section 11.4 codes.
enum class QuantScheme : uint8_t {
  kNone = 0,
  kPerTensorAffine = 1,
  kPerChannelAffine = 2,
  kPerGroupAffine = 3,
  kPerExpertAffine = 4,
  kBlockFp = 5,
  kPerGroupSymmetric = 6,
  kPerChannelSymmetric = 7,
  kPerTensorSymmetric = 8,
};

const char* quant_scheme_name(QuantScheme s);
bool quant_scheme_valid(uint32_t code);
bool quant_scheme_has_zero_points(QuantScheme s);
bool quant_scheme_is_group(QuantScheme s);
uint32_t quant_scheme_bits(QuantScheme s);

// ---------------------------------------------------------------------------
// Subgraphs
// ---------------------------------------------------------------------------
struct Subgraph {
  uint32_t id = 0;
  std::string name;
  IRGraph graph;
  AttrMap attrs;
  SourceLoc loc;
};

// A v2 graph is the root graph plus a flat registry of named subgraphs.
// Subgraphs may call other subgraphs via `subgraph_call`; call cycles are
// rejected by inference and validation.
struct GraphV2 {
  IRGraph root;
  std::vector<Subgraph> subgraphs;
  AttrMap attrs;

  GraphV2() = default;
  explicit GraphV2(IRGraph g) : root(std::move(g)) {}

  Subgraph* add_subgraph(std::string name, IRGraph graph = IRGraph(),
                         AttrMap attrs = AttrMap());
  Subgraph* find_subgraph(const std::string& name);
  const Subgraph* find_subgraph(const std::string& name) const;
  Subgraph* find_subgraph_by_id(uint32_t id);
  const Subgraph* find_subgraph_by_id(uint32_t id) const;

  // Finds a node in the root graph only.
  const IRNode* find_node(NodeId id) const { return root.find_node(id); }
  IRNode* find_node(NodeId id) { return root.find_node(id); }
  const IRValue* find_value(ValueId id) const { return root.find_value(id); }
  IRValue* find_value(ValueId id) { return root.find_value(id); }
};

// Wraps an existing Run 1 graph as a v2 root without copying constants' ids
// (value copy of the IRGraph container; callers may move).
GraphV2 wrap_graph(IRGraph graph);
IRGraph& root_graph(GraphV2& g);
const IRGraph& root_graph(const GraphV2& g);

// ---------------------------------------------------------------------------
// Op registry (v2 additions; base ops remain registered in ir.cpp)
// ---------------------------------------------------------------------------
struct V2OpInfo {
  std::string name;
  int min_inputs = 0;
  int max_inputs = -1;
  int min_outputs = 0;
  int max_outputs = -1;
  bool pure = true;
  bool side_effect = false;
};

const std::vector<V2OpInfo>& v2_op_registry();
const V2OpInfo* find_v2_op(const std::string& op);
const OpInfo* find_base_op(const std::string& op);
bool is_known_op_v2(const std::string& op);
bool is_pure_op_v2(const std::string& op);

// ---------------------------------------------------------------------------
// Shape / dtype inference
// ---------------------------------------------------------------------------
// Infers outputs for a single node. Supports all Run 1 ops and the v2 ops.
// `graph` is used to resolve subgraph call signatures; may be null for
// standalone inference.
struct InferResult {
  bool ok = false;
  std::vector<TensorType> outputs;
  std::vector<Diagnostic> diagnostics;
};

bool infer_node_types_v2(const GraphV2* graph, const IRNode& node,
                         const std::vector<TensorType>& input_types,
                         std::vector<TensorType>& outputs,
                         std::vector<Diagnostic>& diags,
                         size_t declared_outputs = 0);

// Infers and writes output value types for every node in the root and all
// subgraphs. When overwrite is true, inferred types replace existing output
// value types; otherwise existing concrete types must be compatible.
bool infer_graph_types_v2(GraphV2& graph, std::vector<Diagnostic>& diags,
                          bool overwrite = false);

// Returns the deterministic evaluation order of subgraphs so that callees
// precede callers. Returns false on a call cycle.
bool subgraph_evaluation_order(const GraphV2& graph,
                               std::vector<uint32_t>& order,
                               std::string* error = nullptr);

// ---------------------------------------------------------------------------
// Validation
// ---------------------------------------------------------------------------
struct ValidateOptions {
  bool check_types = true;
  bool check_attributes = true;
  bool check_subgraphs = true;
  bool allow_unknown_ops = false;
  bool allow_orphan_values = true;
  size_t max_diagnostics = 0;  // 0 = unlimited
};

struct ValidationResult {
  std::vector<Diagnostic> diagnostics;
  bool ok() const { return !::qwan::ir::has_errors(diagnostics); }
  size_t error_count() const;
  std::string report() const;
};

ValidationResult validate_graph_v2(
    const GraphV2& graph, const ValidateOptions& options = ValidateOptions());

// Structural invariants used by the pass manager after every pass.
bool check_graph_v2_invariants(const GraphV2& graph,
                               std::vector<Diagnostic>& diags);

// ---------------------------------------------------------------------------
// Mutation helpers (deterministic)
// ---------------------------------------------------------------------------
// Reorders root and all subgraphs topologically. Returns false on cycle.
bool reorder_all_topological(GraphV2& graph, std::string* error = nullptr);

// Removes dead nodes (nodes whose outputs are unused and not graph outputs,
// recursively) from root or a subgraph graph. Pure ops only.
size_t remove_dead_nodes(IRGraph& graph);

// Returns a stable textual label for a node for diagnostics/metadata.
std::string node_label(const IRGraph& graph, NodeId id);

// Attribute helpers with node metadata prefix conventions.
std::string meta_key(const std::string& section, const std::string& key);

}  // namespace v2
}  // namespace ir
}  // namespace qwan
