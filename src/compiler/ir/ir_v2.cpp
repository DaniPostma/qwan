#include "ir_v2.hpp"

#include "lowering.hpp"

#include <algorithm>
#include <limits>
#include <map>
#include <queue>
#include <set>
#include <sstream>
#include <utility>

namespace qwan {
namespace ir {
namespace v2 {

namespace {

Diagnostic diag(Diagnostic::Severity sev, const std::string& code,
                const std::string& msg, NodeId node = kInvalidNode,
                ValueId value = kInvalidValue) {
  Diagnostic d;
  d.severity = sev;
  d.code = code;
  d.message = msg;
  d.node = node;
  d.value = value;
  return d;
}

bool err(std::vector<Diagnostic>& diags, const std::string& code,
         const std::string& msg, NodeId node = kInvalidNode,
         ValueId value = kInvalidValue) {
  diags.push_back(diag(Diagnostic::Severity::Error, code, msg, node, value));
  return false;
}

bool is_power_of_two(int64_t v) { return v > 0 && (v & (v - 1)) == 0; }

int64_t static_numel(const std::vector<int64_t>& shape) {
  int64_t n = 1;
  for (int64_t d : shape) {
    if (d < 0) return -1;
    if (d == 0) return 0;
    if (n > std::numeric_limits<int64_t>::max() / d) return -1;
    n *= d;
  }
  return n;
}

std::vector<int64_t> prefix_shape(const std::vector<int64_t>& s,
                                  int64_t tail) {
  if (s.empty()) return {tail};
  std::vector<int64_t> out = s;
  out.back() = tail;
  return out;
}

DType parse_dtype_attr(const AttrMap& attrs, const std::string& key,
                       DType def, std::vector<Diagnostic>& diags,
                       NodeId node) {
  if (!attr_has(attrs, key)) return def;
  if (!attr_is_string(attrs, key)) {
    err(diags, "E_ATTR", key + " must be a dtype string", node);
    return def;
  }
  std::string s = attr_get_string(attrs, key);
  if (s == "i4" || s == "i2" || s == "i3") return DType::I8;  // packed storage
  DType dt = dtype_from_string(s);
  if (dt == DType::UNKNOWN) {
    err(diags, "E_ATTR", key + " has unknown dtype '" + s + "'", node);
    return def;
  }
  return dt;
}

bool infer_v2_op_types(const IRNode& node, const std::vector<TensorType>& in,
                       std::vector<TensorType>& out,
                       std::vector<Diagnostic>& diags) {
  const std::string& op = node.op;
  const AttrMap& attrs = node.attrs;
  const NodeId nid = node.id;

  if (op == "quantize") {
    if (in.size() != 1)
      return err(diags, "E_ARITY", "quantize expects 1 input", nid);
    DType dt = parse_dtype_attr(attrs, "dtype", DType::I8, diags, nid);
    out.push_back(TensorType(dt, in[0].shape, in[0].device));
    return true;
  }
  if (op == "dequantize") {
    if (in.size() != 1)
      return err(diags, "E_ARITY", "dequantize expects 1 input", nid);
    DType dt = parse_dtype_attr(attrs, "dtype", DType::F32, diags, nid);
    out.push_back(TensorType(dt, in[0].shape, in[0].device));
    return true;
  }
  if (op == "cross_entropy" || op == "mse") {
    if (in.size() != 2)
      return err(diags, "E_ARITY", op + " expects 2 inputs", nid);
    if (in[0].shape.size() != in[1].shape.size())
      return err(diags, "E_SHAPE", op + " inputs must have same rank", nid);
    out.push_back(TensorType(DType::F32, {}, in[0].device));
    return true;
  }
  if (op == "fused_add_norm") {
    if (in.size() < 2 || in.size() > 4)
      return err(diags, "E_ARITY",
                 "fused_add_norm expects 2..4 inputs", nid);
    std::string norm = attr_get_string(attrs, "norm", "layernorm");
    if (norm != "layernorm" && norm != "rmsnorm")
      return err(diags, "E_ATTR",
                 "fused_add_norm norm must be layernorm|rmsnorm", nid);
    std::vector<TensorType> add_out;
    if (!infer_op_types("add", {in[0], in[1]}, AttrMap(), 1, add_out,
                        diags))
      return false;
    TensorType y = add_out[0];
    for (size_t i = 2; i < in.size(); ++i) {
      if (!is_broadcastable_to(in[i].shape, y.shape))
        return err(diags, "E_SHAPE",
                   "fused_add_norm parameter is not broadcastable", nid);
      if (!in[i].shape.empty() && !y.shape.empty() &&
          in[i].shape.back() >= 0 && y.shape.back() >= 0 &&
          in[i].shape.back() != y.shape.back() &&
          in[i].shape.back() != 1)
        return err(diags, "E_SHAPE",
                   "fused_add_norm parameter last dim mismatch", nid);
      y.dtype = promote_dtype(y.dtype, in[i].dtype);
    }
    out.push_back(y);
    return true;
  }
  if (op == "fused_attention") {
    if (in.size() < 3 || in.size() > 4)
      return err(diags, "E_ARITY", "fused_attention expects 3..4 inputs", nid);
    if (in[0].shape.size() < 2)
      return err(diags, "E_SHAPE", "fused_attention q rank must be >= 2", nid);
    out.push_back(in[0]);
    return true;
  }
  if (op == "moe_router") {
    if (in.size() < 1 || in.size() > 2)
      return err(diags, "E_ARITY", "moe_router expects 1 or 2 inputs", nid);
    int64_t num_experts = attr_get_int(attrs, "num_experts", 0);
    int64_t top_k = attr_get_int(attrs, "top_k", 0);
    if (num_experts <= 0 || top_k <= 0 || top_k > num_experts)
      return err(diags, "E_ATTR",
                 "moe_router requires num_experts > 0 and 1 <= top_k <= "
                 "num_experts", nid);
    if (in[0].shape.empty())
      return err(diags, "E_SHAPE", "moe_router input rank must be >= 1", nid);
    int64_t tokens = static_numel(std::vector<int64_t>(
        in[0].shape.begin(), in[0].shape.end() - 1));
    if (in[0].shape.size() == 1) tokens = in[0].shape[0];
    std::vector<int64_t> shp{tokens, top_k};
    out.push_back(TensorType(DType::I32, shp, in[0].device));
    out.push_back(TensorType(DType::F32, shp, in[0].device));
    return true;
  }
  if (op == "moe_expert_gemm") {
    if (in.size() < 2 || in.size() > 3)
      return err(diags, "E_ARITY",
                 "moe_expert_gemm expects 2 or 3 inputs", nid);
    if (in[0].shape.empty())
      return err(diags, "E_SHAPE", "moe_expert_gemm x rank must be >= 1", nid);
    const TensorType& w = in[1];
    int64_t in_dim = -1;
    int64_t out_dim = attr_get_int(attrs, "out_features", -1);
    if (w.shape.size() == 3) {
      if (attr_has(attrs, "num_experts") &&
          attr_get_int(attrs, "num_experts", -1) != w.shape[0])
        return err(diags, "E_SHAPE",
                   "moe_expert_gemm expert count mismatch", nid);
      in_dim = w.shape[2];
      if (out_dim < 0) out_dim = w.shape[1];
    } else if (w.shape.size() == 2) {
      bool in_out = attr_get_string(attrs, "weight_layout", "out_in") ==
                    "in_out";
      in_dim = in_out ? w.shape[0] : w.shape[1];
      if (out_dim < 0) out_dim = in_out ? w.shape[1] : w.shape[0];
    } else {
      return err(diags, "E_SHAPE",
                 "moe_expert_gemm weight must be rank 2 or 3", nid);
    }
    int64_t last = in[0].shape.back();
    if (last >= 0 && in_dim >= 0 && last != in_dim)
      return err(diags, "E_SHAPE",
                 "moe_expert_gemm input dim mismatch", nid);
    out.push_back(TensorType(promote_dtype(in[0].dtype, w.dtype),
                             prefix_shape(in[0].shape, out_dim),
                             in[0].device));
    return true;
  }
  if (op == "moe_combine") {
    if (in.size() < 2 || in.size() > 3)
      return err(diags, "E_ARITY", "moe_combine expects 2 or 3 inputs", nid);
    if (in[0].shape.size() < 2)
      return err(diags, "E_SHAPE", "moe_combine input rank must be >= 2", nid);
    std::vector<int64_t> shp = in[0].shape;
    int64_t top_k = attr_get_int(attrs, "top_k", -1);
    if (shp.size() >= 3 && (top_k < 0 || shp[shp.size() - 2] == top_k ||
                            shp[shp.size() - 2] < 0)) {
      shp.erase(shp.end() - 2);
    }
    out.push_back(TensorType(in[0].dtype, shp, in[0].device));
    return true;
  }
  if (op == "moe_layer") {
    if (in.size() < 2 || in.size() > 4)
      return err(diags, "E_ARITY", "moe_layer expects 2..4 inputs", nid);
    int64_t num_experts = attr_get_int(attrs, "num_experts", 0);
    int64_t top_k = attr_get_int(attrs, "top_k", 0);
    if (num_experts <= 0 || top_k <= 0 || top_k > num_experts)
      return err(diags, "E_ATTR",
                 "moe_layer requires num_experts > 0 and 1 <= top_k <= "
                 "num_experts", nid);
    if (in[0].shape.empty())
      return err(diags, "E_SHAPE", "moe_layer input rank must be >= 1", nid);
    out.push_back(TensorType(in[0].dtype, in[0].shape, in[0].device));
    return true;
  }
  if (op == "sparse_matmul" || op == "sparse_linear") {
    if (op == "sparse_matmul" && in.size() != 2)
      return err(diags, "E_ARITY", "sparse_matmul expects 2 inputs", nid);
    if (op == "sparse_linear" && (in.size() < 2 || in.size() > 3))
      return err(diags, "E_ARITY", "sparse_linear expects 2 or 3 inputs", nid);
    std::string pattern = attr_get_string(attrs, "pattern", "unstructured");
    if (pattern != "unstructured" && pattern != "2:4" &&
        pattern != "block")
      return err(diags, "E_ATTR",
                 "sparse pattern must be unstructured|2:4|block", nid);
    if (pattern == "block") {
      std::vector<int64_t> b = attr_get_ints(attrs, "block_shape");
      if (b.empty() || b.size() != 2 || b[0] <= 0 || b[1] <= 0)
        return err(diags, "E_ATTR",
                   "sparse block pattern requires positive 2D block_shape",
                   nid);
    }
    double density = attr_get_float(attrs, "density", -1.0);
    if (attr_has(attrs, "density") &&
        (density < 0.0 || density > 1.0))
      return err(diags, "E_ATTR", "sparse density must be in [0,1]", nid);
    std::vector<TensorType> base_out;
    bool ok = infer_op_types(op == "sparse_matmul" ? "matmul" : "linear",
                             in, attrs, out.size(), base_out, diags);
    if (!ok) return false;
    out = base_out;
    return true;
  }
  if (op == "early_exit_gate") {
    if (in.size() < 1 || in.size() > 2)
      return err(diags, "E_ARITY", "early_exit_gate expects 1 or 2 inputs",
                 nid);
    if (attr_has(attrs, "threshold")) {
      if (!attr_is_float(attrs, "threshold") &&
          !attr_is_int(attrs, "threshold"))
        return err(diags, "E_ATTR", "early_exit_gate threshold must be numeric",
                   nid);
      double t = attr_get_float(attrs, "threshold", 1.0);
      if (t < 0.0 || t > 1.0)
        return err(diags, "E_ATTR",
                   "early_exit_gate threshold must be in [0,1]", nid);
    }
    out.push_back(in[0]);
    out.push_back(TensorType(DType::BOOL, in[0].shape, in[0].device));
    return true;
  }
  if (op == "early_exit_return") {
    if (in.size() != 1)
      return err(diags, "E_ARITY", "early_exit_return expects 1 input", nid);
    out.push_back(in[0]);
    return true;
  }
  if (op == "subgraph_call") {
    // Resolved by infer_graph_types_v2; standalone inference cannot know the
    // callee signature.
    (void)attrs;
    return err(diags, "E_SUBGRAPH",
               "subgraph_call requires callee context", nid);
  }
  return err(diags, "E_OP", "inference not implemented for v2 op '" + op + "'",
             nid);
}

bool infer_one_node(const GraphV2* graph, const IRNode& node,
                    const std::vector<TensorType>& in,
                    std::vector<TensorType>& out,
                    std::vector<Diagnostic>& diags) {
  out.clear();
  const std::string op = node.op;
  if (op == "subgraph_call") {
    if (!graph)
      return err(diags, "E_SUBGRAPH",
                 "subgraph_call requires callee context", node.id);
    if (!attr_has(node.attrs, "subgraph") ||
        !attr_is_string(node.attrs, "subgraph"))
      return err(diags, "E_ATTR",
                 "subgraph_call requires string attr 'subgraph'", node.id);
    std::string name = attr_get_string(node.attrs, "subgraph");
    const Subgraph* sg = graph->find_subgraph(name);
    if (!sg)
      return err(diags, "E_SUBGRAPH",
                 "subgraph_call references unknown subgraph '" + name + "'",
                 node.id);
    if (!sg->graph.inputs.empty() &&
        sg->graph.inputs.size() != in.size())
      return err(diags, "E_SUBGRAPH",
                 "subgraph_call input count does not match subgraph", node.id);
    if (sg->graph.outputs.size() != node.outputs.size())
      return err(diags, "E_SUBGRAPH",
                 "subgraph_call output count does not match subgraph", node.id);
    for (ValueId ov : sg->graph.outputs) {
      const IRValue* v = sg->graph.find_value(ov);
      if (!v)
        return err(diags, "E_SUBGRAPH",
                   "subgraph output value missing", node.id);
      out.push_back(v->type);
    }
    return true;
  }
  if (find_v2_op(op) != nullptr) {
    return infer_v2_op_types(node, in, out, diags);
  }
  const OpInfo* info = find_op(op);
  if (!info) {
    return err(diags, "E_OP", "unknown operation '" + op + "'", node.id);
  }
  if (static_cast<int>(in.size()) < info->min_inputs ||
      (info->max_inputs >= 0 &&
       static_cast<int>(in.size()) > info->max_inputs)) {
    std::ostringstream ss;
    ss << op << " input arity " << in.size() << " not in ["
       << info->min_inputs << "," << info->max_inputs << "]";
    return err(diags, "E_ARITY", ss.str(), node.id);
  }
  size_t declared = node.outputs.empty() ? 0 : node.outputs.size();
  std::vector<Diagnostic> local;
  bool ok = infer_op_types(op, in, node.attrs, declared, out, local);
  for (auto& d : local) {
    if (d.node == kInvalidNode) d.node = node.id;
    if (!d.loc.valid()) d.loc = node.loc;
    diags.push_back(std::move(d));
  }
  return ok;
}

bool infer_graph_into(GraphV2* full, IRGraph& g, bool overwrite,
                      std::vector<Diagnostic>& diags) {
  std::vector<NodeId> order;
  std::string terr;
  if (!g.toposort(order, &terr)) {
    return err(diags, "E_CYCLE", terr);
  }
  bool all_ok = true;
  for (NodeId nid : order) {
    if (nid >= g.nodes.size()) {
      err(diags, "E_NODE_REF", "toposort produced invalid node id", nid);
      all_ok = false;
      continue;
    }
    const IRNode& node = g.nodes[nid];
    std::vector<TensorType> in_types;
    in_types.reserve(node.inputs.size());
    bool inputs_ok = true;
    for (ValueId vid : node.inputs) {
      const IRValue* v = g.find_value(vid);
      if (!v) {
        err(diags, "E_INPUT_REF", "node input references missing value", nid,
            vid);
        inputs_ok = false;
        break;
      }
      in_types.push_back(v->type);
    }
    if (!inputs_ok) {
      all_ok = false;
      continue;
    }
    std::vector<TensorType> out_types;
    std::vector<Diagnostic> local;
    bool ok = infer_one_node(full, node, in_types, out_types, local);
    for (auto& d : local) {
      if (!d.loc.valid()) d.loc = node.loc;
      diags.push_back(std::move(d));
    }
    if (!ok) {
      all_ok = false;
      continue;
    }
    if (out_types.size() != node.outputs.size()) {
      err(diags, "E_OUTPUT_ARITY",
          "inference produced " + std::to_string(out_types.size()) +
              " outputs but node declares " +
              std::to_string(node.outputs.size()),
          nid);
      all_ok = false;
      continue;
    }
    for (size_t i = 0; i < out_types.size(); ++i) {
      IRValue* v = g.find_value(node.outputs[i]);
      if (!v) continue;  // reported by validation
      if (overwrite || v->type.dtype == DType::UNKNOWN) {
        v->type = out_types[i];
        continue;
      }
      bool uninitialized =
          (v->type.shape.empty() && !out_types[i].shape.empty());
      if (uninitialized) {
        v->type = out_types[i];
        continue;
      }
      TensorType merged;
      if (!merge_types(v->type, out_types[i], merged)) {
        err(diags, "E_TYPE",
            "declared output type " + v->type.str() + " conflicts with inferred " +
                out_types[i].str(),
            nid, node.outputs[i]);
        all_ok = false;
      } else {
        v->type = merged;
      }
    }
  }
  return all_ok;
}

bool validate_single_graph(const GraphV2& full, const IRGraph& g,
                           const ValidateOptions& options, bool is_root,
                           std::vector<Diagnostic>& diags) {
  const std::string scope = is_root ? "root" : "subgraph";
  bool ok = true;

  for (size_t i = 0; i < g.values.size(); ++i) {
    if (g.values[i].id != static_cast<ValueId>(i)) {
      ok = err(diags, "E_VALUE_ID", scope + ": value id does not match index",
               kInvalidNode, static_cast<ValueId>(i));
    }
  }
  for (size_t i = 0; i < g.nodes.size(); ++i) {
    if (g.nodes[i].id != static_cast<NodeId>(i)) {
      ok = err(diags, "E_NODE_ID", scope + ": node id does not match index",
               static_cast<NodeId>(i));
    }
  }
  for (ValueId id : g.inputs) {
    if (!g.find_value(id)) {
      ok = err(diags, "E_INPUT_REF",
               scope + ": graph input references missing value",
               kInvalidNode, id);
    }
  }
  for (ValueId id : g.outputs) {
    if (!g.find_value(id)) {
      ok = err(diags, "E_OUTPUT_REF",
               scope + ": graph output references missing value",
               kInvalidNode, id);
    }
  }
  std::vector<Diagnostic> cdiags;
  g.constants.validate(cdiags);
  for (auto& d : cdiags) {
    d.message = scope + ": " + d.message;
    diags.push_back(std::move(d));
    if (d.severity == Diagnostic::Severity::Error) ok = false;
  }

  for (const IRNode& node : g.nodes) {
    const V2OpInfo* v2i = find_v2_op(node.op);
    const OpInfo* base = v2i ? nullptr : find_op(node.op);
    if (!v2i && !base && !options.allow_unknown_ops) {
      ok = err(diags, "E_OP", scope + ": unknown op '" + node.op + "'",
               node.id);
      continue;
    }
    int min_in = v2i ? v2i->min_inputs : (base ? base->min_inputs : 0);
    int max_in = v2i ? v2i->max_inputs : (base ? base->max_inputs : -1);
    int min_out = v2i ? v2i->min_outputs : (base ? base->min_outputs : 0);
    int max_out = v2i ? v2i->max_outputs : (base ? base->max_outputs : -1);
    int nin = static_cast<int>(node.inputs.size());
    int nout = static_cast<int>(node.outputs.size());
    if (nin < min_in || (max_in >= 0 && nin > max_in)) {
      ok = err(diags, "E_ARITY",
               scope + ": " + node.op + " input arity " +
                   std::to_string(nin) + " out of range",
               node.id);
    }
    if (nout < min_out || (max_out >= 0 && nout > max_out)) {
      ok = err(diags, "E_ARITY",
               scope + ": " + node.op + " output arity " +
                   std::to_string(nout) + " out of range",
               node.id);
    }
    for (ValueId vid : node.inputs) {
      if (!g.find_value(vid)) {
        ok = err(diags, "E_INPUT_REF",
                 scope + ": node input references missing value", node.id, vid);
      }
    }
    for (ValueId vid : node.outputs) {
      const IRValue* v = g.find_value(vid);
      if (!v) {
        ok = err(diags, "E_OUTPUT_REF",
                 scope + ": node output references missing value", node.id,
                 vid);
      } else if (v->producer != kInvalidNode && v->producer != node.id) {
        ok = err(diags, "E_PRODUCER",
                 scope + ": value producer mismatch", node.id, vid);
      }
    }
    if (options.check_attributes) {
      if (node.op == "moe_router" || node.op == "moe_layer") {
        int64_t ne = attr_get_int(node.attrs, "num_experts", 0);
        int64_t tk = attr_get_int(node.attrs, "top_k", 0);
        if (ne <= 0 || tk <= 0 || tk > ne) {
          ok = err(diags, "E_ATTR",
                   scope + ": " + node.op +
                       " requires valid num_experts/top_k",
                   node.id);
        }
      }
      if (node.op == "subgraph_call") {
        if (!attr_is_string(node.attrs, "subgraph")) {
          ok = err(diags, "E_ATTR",
                   scope + ": subgraph_call requires string attr 'subgraph'",
                   node.id);
        } else {
          const Subgraph* sg =
              full.find_subgraph(attr_get_string(node.attrs, "subgraph"));
          if (!sg) {
            ok = err(diags, "E_SUBGRAPH",
                     scope + ": subgraph_call references unknown subgraph",
                     node.id);
          } else {
            if (node.inputs.size() != sg->graph.inputs.size()) {
              ok = err(diags, "E_SUBGRAPH",
                       scope + ": subgraph_call input count mismatch",
                       node.id);
            }
            if (node.outputs.size() != sg->graph.outputs.size()) {
              ok = err(diags, "E_SUBGRAPH",
                       scope + ": subgraph_call output count mismatch",
                       node.id);
            }
          }
        }
      }
      if ((node.op == "sparse_matmul" || node.op == "sparse_linear") &&
          attr_has(node.attrs, "density")) {
        double den = attr_get_float(node.attrs, "density", -1.0);
        if (den < 0.0 || den > 1.0) {
          ok = err(diags, "E_ATTR",
                   scope + ": sparse density must be in [0,1]", node.id);
        }
      }
      if (node.op == "quantize") {
        if (attr_has(node.attrs, "group_size")) {
          int64_t gs = attr_get_int(node.attrs, "group_size", 0);
          if (!is_power_of_two(gs) || gs < 2 || gs > 4096) {
            ok = err(diags, "E_ATTR",
                     scope + ": quantize group_size must be a power of two in "
                             "[2,4096]",
                     node.id);
          }
        }
      }
    }
  }

  std::vector<NodeId> order;
  std::string terr;
  if (!g.toposort(order, &terr)) {
    ok = err(diags, "E_CYCLE", scope + ": " + terr);
  }

  if (options.check_types) {
    GraphV2 copy;
    copy.root = g;
    copy.subgraphs = full.subgraphs;
    std::vector<Diagnostic> tdiags;
    infer_graph_into(&copy, copy.root, false, tdiags);
    for (auto& d : tdiags) {
      d.message = scope + ": " + d.message;
      if (d.severity == Diagnostic::Severity::Error) ok = false;
      diags.push_back(std::move(d));
    }
  }
  return ok;
}

}  // namespace

// ---------------------------------------------------------------------------
// Quantization helpers
// ---------------------------------------------------------------------------
const char* quant_scheme_name(QuantScheme s) {
  switch (s) {
    case QuantScheme::kNone: return "none";
    case QuantScheme::kPerTensorAffine: return "per_tensor_affine";
    case QuantScheme::kPerChannelAffine: return "per_channel_affine";
    case QuantScheme::kPerGroupAffine: return "per_group_affine";
    case QuantScheme::kPerExpertAffine: return "per_expert_affine";
    case QuantScheme::kBlockFp: return "block_fp";
    case QuantScheme::kPerGroupSymmetric: return "per_group_symmetric";
    case QuantScheme::kPerChannelSymmetric: return "per_channel_symmetric";
    case QuantScheme::kPerTensorSymmetric: return "per_tensor_symmetric";
  }
  return "invalid";
}

bool quant_scheme_valid(uint32_t code) { return code <= 8; }

bool quant_scheme_has_zero_points(QuantScheme s) {
  return s == QuantScheme::kPerTensorAffine ||
         s == QuantScheme::kPerChannelAffine ||
         s == QuantScheme::kPerGroupAffine ||
         s == QuantScheme::kPerExpertAffine;
}

bool quant_scheme_is_group(QuantScheme s) {
  return s == QuantScheme::kPerGroupAffine ||
         s == QuantScheme::kPerGroupSymmetric || s == QuantScheme::kBlockFp;
}

uint32_t quant_scheme_bits(QuantScheme s) {
  switch (s) {
    case QuantScheme::kNone: return 32;
    case QuantScheme::kBlockFp: return 8;
    case QuantScheme::kPerTensorAffine:
    case QuantScheme::kPerChannelAffine:
    case QuantScheme::kPerGroupAffine:
    case QuantScheme::kPerGroupSymmetric:
    case QuantScheme::kPerChannelSymmetric:
    case QuantScheme::kPerTensorSymmetric: return 8;
  }
  return 8;
}

// ---------------------------------------------------------------------------
// GraphV2
// ---------------------------------------------------------------------------
Subgraph* GraphV2::add_subgraph(std::string name, IRGraph graph,
                                AttrMap attrs) {
  Subgraph sg;
  sg.id = static_cast<uint32_t>(subgraphs.size());
  sg.name = std::move(name);
  sg.graph = std::move(graph);
  sg.attrs = std::move(attrs);
  subgraphs.push_back(std::move(sg));
  return &subgraphs.back();
}

Subgraph* GraphV2::find_subgraph(const std::string& name) {
  for (auto& s : subgraphs) {
    if (s.name == name) return &s;
  }
  return nullptr;
}

const Subgraph* GraphV2::find_subgraph(const std::string& name) const {
  for (const auto& s : subgraphs) {
    if (s.name == name) return &s;
  }
  return nullptr;
}

Subgraph* GraphV2::find_subgraph_by_id(uint32_t id) {
  for (auto& s : subgraphs) {
    if (s.id == id) return &s;
  }
  return nullptr;
}

const Subgraph* GraphV2::find_subgraph_by_id(uint32_t id) const {
  for (const auto& s : subgraphs) {
    if (s.id == id) return &s;
  }
  return nullptr;
}

GraphV2 wrap_graph(IRGraph graph) { return GraphV2(std::move(graph)); }

IRGraph& root_graph(GraphV2& g) { return g.root; }
const IRGraph& root_graph(const GraphV2& g) { return g.root; }

// ---------------------------------------------------------------------------
// Op registry
// ---------------------------------------------------------------------------
const std::vector<V2OpInfo>& v2_op_registry() {
  static const std::vector<V2OpInfo> reg = {
      // name, min_in, max_in, min_out, max_out, pure, side_effect
      {"quantize", 1, 1, 1, 1, true, false},
      {"dequantize", 1, 1, 1, 1, true, false},
      {"cross_entropy", 2, 2, 1, 1, true, false},
      {"mse", 2, 2, 1, 1, true, false},
      {"fused_add_norm", 2, 4, 1, 1, true, false},
      {"fused_attention", 3, 4, 1, 1, true, false},
      {"moe_router", 1, 2, 2, 2, true, false},
      {"moe_expert_gemm", 2, 3, 1, 1, true, false},
      {"moe_combine", 2, 3, 1, 1, true, false},
      {"moe_layer", 2, 4, 1, 1, true, false},
      {"sparse_matmul", 2, 2, 1, 1, true, false},
      {"sparse_linear", 2, 3, 1, 1, true, false},
      {"early_exit_gate", 1, 2, 2, 2, false, true},
      {"early_exit_return", 1, 1, 1, 1, false, true},
      {"subgraph_call", 0, -1, 0, -1, true, false},
  };
  return reg;
}

const V2OpInfo* find_v2_op(const std::string& op) {
  for (const auto& info : v2_op_registry()) {
    if (info.name == op) return &info;
  }
  return nullptr;
}

const OpInfo* find_base_op(const std::string& op) { return find_op(op); }

bool is_known_op_v2(const std::string& op) {
  return find_v2_op(op) != nullptr || find_op(op) != nullptr;
}

bool is_pure_op_v2(const std::string& op) {
  if (const V2OpInfo* i = find_v2_op(op)) return i->pure;
  const OpInfo* i = find_op(op);
  return i ? i->pure : false;
}

// ---------------------------------------------------------------------------
// Inference
// ---------------------------------------------------------------------------
bool infer_node_types_v2(const GraphV2* graph, const IRNode& node,
                         const std::vector<TensorType>& input_types,
                         std::vector<TensorType>& outputs,
                         std::vector<Diagnostic>& diags,
                         size_t declared_outputs) {
  outputs.clear();
  std::vector<Diagnostic> local;
  bool ok = infer_one_node(graph, node, input_types, outputs, local);
  if (declared_outputs > 0 && outputs.size() > declared_outputs) {
    outputs.resize(declared_outputs);
  }
  for (auto& d : local) {
    if (d.node == kInvalidNode) d.node = node.id;
    if (!d.loc.valid()) d.loc = node.loc;
    diags.push_back(std::move(d));
  }
  return ok;
}

bool subgraph_evaluation_order(const GraphV2& graph,
                               std::vector<uint32_t>& order,
                               std::string* error) {
  const size_t n = graph.subgraphs.size();
  std::map<std::string, size_t> by_name;
  for (size_t i = 0; i < n; ++i) {
    if (!by_name.emplace(graph.subgraphs[i].name, i).second) {
      if (error) *error = "duplicate subgraph name '" +
                          graph.subgraphs[i].name + "'";
      return false;
    }
  }
  std::vector<std::set<size_t>> deps(n);
  for (size_t i = 0; i < n; ++i) {
    for (const IRNode& node : graph.subgraphs[i].graph.nodes) {
      if (node.op != "subgraph_call") continue;
      std::string target = attr_get_string(node.attrs, "subgraph", "");
      auto it = by_name.find(target);
      if (it == by_name.end()) continue;  // reported by validation
      if (it->second == i) {
        if (error) *error = "subgraph '" + target + "' calls itself";
        return false;
      }
      deps[i].insert(it->second);  // subgraph i depends on callee target
    }
  }
  // Kahn's algorithm over callee -> caller edges so callees are emitted before
  // any subgraph that calls them.
  std::vector<std::vector<size_t>> dependents(n);
  std::vector<int> indeg(n, 0);
  for (size_t i = 0; i < n; ++i) {
    indeg[i] = static_cast<int>(deps[i].size());
    for (size_t callee : deps[i]) dependents[callee].push_back(i);
  }
  std::set<size_t> ready;
  for (size_t i = 0; i < n; ++i) {
    if (indeg[i] == 0) ready.insert(i);
  }
  order.clear();
  order.reserve(n);
  while (!ready.empty()) {
    size_t cur = *ready.begin();
    ready.erase(ready.begin());
    order.push_back(graph.subgraphs[cur].id);
    for (size_t caller : dependents[cur]) {
      if (--indeg[caller] == 0) ready.insert(caller);
    }
  }
  if (order.size() != n) {
    if (error) *error = "subgraph call graph contains a cycle";
    return false;
  }
  return true;
}

bool infer_graph_types_v2(GraphV2& graph, std::vector<Diagnostic>& diags,
                          bool overwrite) {
  std::vector<uint32_t> order;
  std::string serr;
  if (!subgraph_evaluation_order(graph, order, &serr)) {
    return err(diags, "E_SUBGRAPH", serr);
  }
  bool ok = true;
  for (uint32_t sid : order) {
    Subgraph* sg = graph.find_subgraph_by_id(sid);
    if (!sg) continue;
    if (!infer_graph_into(&graph, sg->graph, overwrite, diags)) ok = false;
  }
  if (!infer_graph_into(&graph, graph.root, overwrite, diags)) ok = false;
  return ok;
}

// ---------------------------------------------------------------------------
// Validation
// ---------------------------------------------------------------------------
size_t ValidationResult::error_count() const {
  size_t n = 0;
  for (const auto& d : diagnostics) {
    if (d.is_error()) ++n;
  }
  return n;
}

std::string ValidationResult::report() const {
  return format_diagnostics(diagnostics);
}

ValidationResult validate_graph_v2(const GraphV2& graph,
                                   const ValidateOptions& options) {
  ValidationResult result;
  std::vector<Diagnostic>& diags = result.diagnostics;

  std::map<std::string, uint32_t> names;
  std::map<uint32_t, uint32_t> ids;
  for (size_t i = 0; i < graph.subgraphs.size(); ++i) {
    const Subgraph& sg = graph.subgraphs[i];
    if (sg.name.empty()) {
      err(diags, "E_SUBGRAPH", "subgraph at index " + std::to_string(i) +
                                   " has empty name");
    }
    if (!names.emplace(sg.name, sg.id).second) {
      err(diags, "E_SUBGRAPH",
          "duplicate subgraph name '" + sg.name + "'");
    }
    if (!ids.emplace(sg.id, static_cast<uint32_t>(i)).second) {
      err(diags, "E_SUBGRAPH",
          "duplicate subgraph id " + std::to_string(sg.id));
    }
    if (sg.id != static_cast<uint32_t>(i)) {
      err(diags, "E_SUBGRAPH",
          "subgraph id does not match index for '" + sg.name + "'");
    }
  }

  validate_single_graph(graph, graph.root, options, true, diags);

  if (options.check_subgraphs) {
    std::vector<uint32_t> order;
    std::string serr;
    if (!subgraph_evaluation_order(graph, order, &serr)) {
      err(diags, "E_SUBGRAPH", serr);
    }
    for (const Subgraph& sg : graph.subgraphs) {
      validate_single_graph(graph, sg.graph, options, false, diags);
      // Check subgraph input values are actually declared as graph inputs and
      // outputs are present.
      for (ValueId iv : sg.graph.inputs) {
        if (!sg.graph.find_value(iv)) {
          err(diags, "E_INPUT_REF",
              "subgraph '" + sg.name + "' input value missing");
        }
      }
      for (ValueId ov : sg.graph.outputs) {
        if (!sg.graph.find_value(ov)) {
          err(diags, "E_OUTPUT_REF",
              "subgraph '" + sg.name + "' output value missing");
        }
      }
    }
  }

  if (options.max_diagnostics > 0 &&
      diags.size() > options.max_diagnostics) {
    diags.resize(options.max_diagnostics);
  }
  return result;
}

bool check_graph_v2_invariants(const GraphV2& graph,
                               std::vector<Diagnostic>& diags) {
  ValidateOptions opts;
  opts.check_types = true;
  opts.check_attributes = true;
  opts.check_subgraphs = true;
  ValidationResult r = validate_graph_v2(graph, opts);
  for (auto& d : r.diagnostics) diags.push_back(std::move(d));
  return r.ok();
}

// ---------------------------------------------------------------------------
// Mutation helpers
// ---------------------------------------------------------------------------
bool reorder_all_topological(GraphV2& graph, std::string* error) {
  for (auto& sg : graph.subgraphs) {
    std::string err;
    if (!sg.graph.reorder_topological(&err)) {
      if (error) *error = "subgraph '" + sg.name + "': " + err;
      return false;
    }
  }
  std::string err;
  if (!graph.root.reorder_topological(&err)) {
    if (error) *error = "root: " + err;
    return false;
  }
  return true;
}

size_t remove_dead_nodes(IRGraph& graph) {
  std::vector<NodeId> order;
  if (!graph.toposort(order, nullptr)) return 0;
  std::set<ValueId> used(graph.outputs.begin(), graph.outputs.end());
  std::vector<NodeId> dead;
  for (auto it = order.rbegin(); it != order.rend(); ++it) {
    NodeId nid = *it;
    if (nid >= graph.nodes.size()) continue;
    const IRNode& node = graph.nodes[nid];
    bool live = false;
    for (ValueId ov : node.outputs) {
      if (used.count(ov)) {
        live = true;
        break;
      }
    }
    if (!live && node.op != "output" && is_pure_op_v2(node.op) &&
        node.flags == 0) {
      dead.push_back(nid);
      continue;
    }
    for (ValueId iv : node.inputs) used.insert(iv);
  }
  if (dead.empty()) return 0;
  std::sort(dead.begin(), dead.end());
  return graph.remove_nodes(dead);
}

std::string node_label(const IRGraph& graph, NodeId id) {
  const IRNode* n = graph.find_node(id);
  if (!n) return "#" + std::to_string(id) + ":<missing>";
  std::string s = "#" + std::to_string(id) + ":";
  if (!n->name.empty()) s += n->name + "(" + n->op + ")";
  else s += n->op;
  return s;
}

std::string meta_key(const std::string& section, const std::string& key) {
  if (section.empty()) return key;
  return section + "." + key;
}

}  // namespace v2
}  // namespace ir
}  // namespace qwan
