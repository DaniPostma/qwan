// Lowering from a declarative module representation into the QWAN neural IR.
#pragma once

#include <functional>
#include <string>
#include <vector>

#include "ir.hpp"

namespace qwan {
namespace ir {

// ---------------------------------------------------------------------------
// Declarative input representation
// ---------------------------------------------------------------------------
struct TensorDecl {
  std::string name;
  TensorType type;
  bool is_parameter = false;
  bool has_initial_data = false;
  std::vector<uint8_t> initial_data;  // raw little-endian row-major bytes
  AttrMap attrs;
  SourceLoc loc;
};

struct OpDecl {
  std::string op;
  std::vector<std::string> inputs;
  std::vector<std::string> outputs;
  AttrMap attrs;
  std::string name;
  SourceLoc loc;
};

// Generic graph node used when the frontend supplies explicit nodes + edges
// rather than an ordered op list.
struct GraphNodeDecl {
  std::string name;
  std::string op;
  std::vector<std::string> output_names;
  AttrMap attrs;
  SourceLoc loc;
};

struct EdgeDecl {
  std::string src;
  std::string dst;
  int input_slot = -1;
  int output_slot = 0;  // currently informational; src names the value
};

struct LoweringInput {
  std::vector<TensorDecl> tensors;
  std::vector<OpDecl> ops;
  std::vector<GraphNodeDecl> nodes;
  std::vector<EdgeDecl> edges;
  std::vector<std::string> inputs;
  std::vector<std::string> outputs;
  AttrMap metadata;
  std::string module_name;
};

// Callback adapter for A08 AST-lite structures. Any callback may be null.
struct ModuleBridge {
  std::function<std::string()> module_name;
  std::function<std::vector<TensorDecl>()> tensors;
  std::function<std::vector<OpDecl>()> ops;
  std::function<std::vector<GraphNodeDecl>()> nodes;
  std::function<std::vector<EdgeDecl>()> edges;
  std::function<std::vector<std::string>()> inputs;
  std::function<std::vector<std::string>()> outputs;
  std::function<AttrMap()> metadata;
};

LoweringInput adapt_bridge(const ModuleBridge& bridge);

struct LoweringOptions {
  bool infer_shapes = true;
  bool allow_implicit_inputs = true;
  bool intern_constants = true;
  uint32_t constant_alignment = 64;
};

struct LoweringResult {
  IRGraph graph;
  std::vector<Diagnostic> diagnostics;
  bool ok() const { return !has_errors(diagnostics); }
};

// Lower a declarative module into an IR graph with inferred output types.
LoweringResult lower_module(const LoweringInput& input,
                            const LoweringOptions& options = LoweringOptions());
LoweringResult lower_from_bridge(const ModuleBridge& bridge,
                                 const LoweringOptions& options =
                                     LoweringOptions());

// ---------------------------------------------------------------------------
// Shape and dtype inference
// ---------------------------------------------------------------------------
// Computes the expected output tensor types for a node. Diagnostics are
// appended for arity/attribute/shape errors. Returns false when inference
// fails; partial results may still be present in outputs.
bool infer_node_types(const IRNode& node, const std::vector<TensorType>& inputs,
                      std::vector<TensorType>& outputs,
                      std::vector<Diagnostic>& diags,
                      size_t declared_outputs = 0);

bool infer_op_types(const std::string& op, const std::vector<TensorType>& inputs,
                    const AttrMap& attrs, size_t declared_outputs,
                    std::vector<TensorType>& outputs,
                    std::vector<Diagnostic>& diags);

bool infer_output_types(const IRNode& node, const std::vector<TensorType>& inputs,
                        std::vector<TensorType>& outputs,
                        std::vector<Diagnostic>& diags);

}  // namespace ir
}  // namespace qwan
