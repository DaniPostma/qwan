#include "op_fusion.hpp"

#include <algorithm>
#include <map>
#include <set>
#include <sstream>
#include <utility>
#include <vector>

namespace qwan {
namespace ir {

namespace {

// Returns the unique consumer node of value v when v is consumed exactly once
// and (unless allow_graph_output) is not itself a graph output.
bool sole_consumer(const IRGraph& g, ValueId v, bool allow_graph_output,
                   NodeId& consumer) {
  if (!allow_graph_output) {
    for (ValueId o : g.outputs) {
      if (o == v) return false;
    }
  }
  size_t uses = 0;
  NodeId found = kInvalidNode;
  for (const auto& n : g.nodes) {
    for (ValueId in : n.inputs) {
      if (in == v) {
        ++uses;
        found = n.id;
      }
    }
  }
  if (uses != 1) return false;
  consumer = found;
  return true;
}

bool is_constant_value(const IRGraph& g, ValueId id, const IRValue*& value,
                       const ConstantEntry*& entry) {
  const IRValue* v = g.find_value(id);
  if (!v || !v->is_constant) return false;
  const ConstantEntry* c = g.constants.get(v->constant_id);
  if (!c) return false;
  if (!c->type.is_fully_static()) return false;
  // Only small/standard floating constants are statically eligible for norm
  // parameter folding. Integer/bool constants are skipped.
  if (c->type.dtype != DType::F32 && c->type.dtype != DType::F16 &&
      c->type.dtype != DType::BF16) {
    return false;
  }
  value = v;
  entry = c;
  return true;
}

// Shape eligible for a per-channel scale/bias folded into a norm parameter.
bool norm_param_shape_ok(const std::vector<int64_t>& cshape,
                         const TensorType& x) {
  if (cshape.empty()) return true;  // scalar
  bool scalar = true;
  for (int64_t d : cshape) {
    if (d != 1) {
      scalar = false;
      break;
    }
  }
  if (scalar) return true;
  if (x.shape.empty()) return false;
  int64_t d = x.shape.back();
  if (d < 0) return false;
  if (cshape.back() != d) return false;
  if (cshape.size() > x.shape.size()) return false;
  return is_broadcastable_to(cshape, x.shape);
}

bool find_other_addend(const IRNode& node, ValueId cur, ValueId& other) {
  if (node.inputs.size() != 2) return false;
  if (node.inputs[0] == cur && node.inputs[1] != cur) {
    other = node.inputs[1];
    return true;
  }
  if (node.inputs[1] == cur && node.inputs[0] != cur) {
    other = node.inputs[0];
    return true;
  }
  return false;
}

// ---------------------------------------------------------------------------
// Pass 1: matmul + add(bias) -> linear
// ---------------------------------------------------------------------------
bool try_fuse_matmul_add(IRGraph& g) {
  std::vector<NodeId> order;
  if (!g.toposort(order, nullptr)) return false;
  for (NodeId nid : order) {
    const IRNode* mm = g.find_node(nid);
    if (!mm || mm->op != "matmul") continue;
    if (mm->inputs.size() != 2 || mm->outputs.size() != 1) continue;
    ValueId mmOut = mm->outputs[0];
    const IRValue* outv = g.find_value(mmOut);
    if (!outv || outv->type.shape.size() != 2) continue;
    const IRValue* wv = g.find_value(mm->inputs[1]);
    if (!wv || wv->type.shape.size() != 2) continue;

    NodeId addId = kInvalidNode;
    if (!sole_consumer(g, mmOut, false, addId)) continue;
    const IRNode* add = g.find_node(addId);
    if (!add || add->op != "add" || add->inputs.size() != 2 ||
        add->outputs.size() != 1)
      continue;
    ValueId bias = kInvalidValue;
    if (!find_other_addend(*add, mmOut, bias)) continue;
    const IRValue* bv = g.find_value(bias);
    if (!bv) continue;
    bool bias_ok = bv->type.shape.size() <= 1;
    if (!bias_ok && bv->is_constant) {
      bias_ok = is_broadcastable_to(bv->type.shape, outv->type.shape);
    }
    if (!bias_ok) continue;

    // Build transformed node before mutating the graph.
    IRNode fused;
    fused.op = "linear";
    fused.inputs = {mm->inputs[0], mm->inputs[1], bias};
    fused.outputs = add->outputs;
    fused.attrs = mm->attrs;
    fused.attrs["weight_layout"] = attr_string("in_out");
    fused.attrs["fused_from"] = attr_string("matmul+add");
    fused.name = add->name.empty() ? mm->name : add->name;
    fused.loc = mm->loc.valid() ? mm->loc : add->loc;
    fused.flags = kNodePure | kNodeFused;

    std::vector<NodeId> dead = {nid, addId};
    g.remove_nodes(dead);
    g.add_node(fused.op, fused.inputs, fused.outputs, fused.attrs, fused.name,
               fused.loc, fused.flags);
    g.reorder_topological(nullptr);
    return true;
  }
  return false;
}

// ---------------------------------------------------------------------------
// Pass 2: linear + relu/gelu/silu -> fused_linear_activation
// ---------------------------------------------------------------------------
bool try_fuse_linear_activation(IRGraph& g) {
  std::vector<NodeId> order;
  if (!g.toposort(order, nullptr)) return false;
  for (NodeId nid : order) {
    const IRNode* lin = g.find_node(nid);
    if (!lin || lin->op != "linear") continue;
    if (lin->inputs.size() < 2 || lin->inputs.size() > 3 ||
        lin->outputs.size() != 1)
      continue;
    ValueId linOut = lin->outputs[0];
    NodeId actId = kInvalidNode;
    if (!sole_consumer(g, linOut, false, actId)) continue;
    const IRNode* act = g.find_node(actId);
    if (!act) continue;
    if (act->op != "relu" && act->op != "gelu" && act->op != "silu") continue;
    if (act->inputs.size() != 1 || act->inputs[0] != linOut) continue;
    if (act->outputs.size() != 1) continue;
    const IRValue* lv = g.find_value(linOut);
    const IRValue* av = g.find_value(act->outputs[0]);
    if (!lv || !av || !types_compatible(lv->type, av->type)) continue;

    IRNode fused;
    fused.op = "fused_linear_activation";
    fused.inputs = lin->inputs;
    fused.outputs = act->outputs;
    fused.attrs = lin->attrs;
    fused.attrs["activation"] = attr_string(act->op);
    fused.attrs["fused_from"] = attr_string("linear+" + act->op);
    fused.name = lin->name.empty() ? act->name : lin->name;
    fused.loc = lin->loc.valid() ? lin->loc : act->loc;
    fused.flags = kNodePure | kNodeFused;

    std::vector<NodeId> dead = {nid, actId};
    g.remove_nodes(dead);
    g.add_node(fused.op, fused.inputs, fused.outputs, fused.attrs, fused.name,
               fused.loc, fused.flags);
    g.reorder_topological(nullptr);
    return true;
  }
  return false;
}

// ---------------------------------------------------------------------------
// Pass 3: norm + constant scale/bias folding
// ---------------------------------------------------------------------------
bool try_fold_norm_scale_bias(IRGraph& g) {
  std::vector<NodeId> order;
  if (!g.toposort(order, nullptr)) return false;
  for (NodeId nid : order) {
    const IRNode* norm = g.find_node(nid);
    if (!norm) continue;
    if (norm->op != "layernorm" && norm->op != "rmsnorm") continue;
    if (norm->inputs.empty() || norm->outputs.size() != 1) continue;
    const IRValue* xv = g.find_value(norm->inputs[0]);
    if (!xv) continue;

    std::vector<ValueId> cur_inputs = norm->inputs;
    ValueId cur_out = norm->outputs[0];
    std::vector<NodeId> dead = {nid};
    bool weight_folded = cur_inputs.size() >= 2;
    bool bias_folded = cur_inputs.size() >= 3;
    bool changed = false;
    std::string chain_suffix;

    for (int step = 0; step < 4; ++step) {
      NodeId cid = kInvalidNode;
      if (!sole_consumer(g, cur_out, false, cid)) break;
      if (std::find(dead.begin(), dead.end(), cid) != dead.end()) break;
      const IRNode* consumer = g.find_node(cid);
      if (!consumer || consumer->outputs.size() != 1) break;
      ValueId other = kInvalidValue;
      if (!find_other_addend(*consumer, cur_out, other)) break;
      const IRValue* cv = nullptr;
      const ConstantEntry* ce = nullptr;
      if (!is_constant_value(g, other, cv, ce)) break;
      if (!norm_param_shape_ok(ce->type.shape, xv->type)) break;
      if (xv->type.dtype != DType::UNKNOWN &&
          ce->type.dtype != DType::UNKNOWN &&
          xv->type.dtype != ce->type.dtype)
        break;

      if (!weight_folded && cur_inputs.size() == 1 && consumer->op == "mul") {
        cur_inputs.push_back(other);
        dead.push_back(cid);
        cur_out = consumer->outputs[0];
        weight_folded = true;
        changed = true;
        chain_suffix += "+scale";
        continue;
      }
      if (!bias_folded && cur_inputs.size() >= 2 &&
          cur_inputs.size() <= 2 && consumer->op == "add") {
        cur_inputs.push_back(other);
        dead.push_back(cid);
        cur_out = consumer->outputs[0];
        bias_folded = true;
        changed = true;
        chain_suffix += "+bias";
        break;
      }
      break;
    }
    if (!changed) continue;

    IRNode fused;
    fused.op = norm->op;
    fused.inputs = cur_inputs;
    fused.outputs = {cur_out};
    fused.attrs = norm->attrs;
    fused.attrs["folded_scale"] = attr_bool(chain_suffix.find("+scale") !=
                                            std::string::npos);
    fused.attrs["folded_bias"] = attr_bool(chain_suffix.find("+bias") !=
                                           std::string::npos);
    fused.attrs["fused_from"] = attr_string(norm->op + "+scale/bias");
    fused.name = norm->name;
    fused.loc = norm->loc;
    fused.flags = kNodePure | kNodeFused;

    // Choose a deterministic fused node name based on the original node id.
    if (fused.name.empty()) fused.name = norm->op + "_" + std::to_string(nid);
    std::sort(dead.begin(), dead.end());
    dead.erase(std::unique(dead.begin(), dead.end()), dead.end());
    g.remove_nodes(dead);
    g.add_node(fused.op, fused.inputs, fused.outputs, fused.attrs, fused.name,
               fused.loc, fused.flags);
    g.reorder_topological(nullptr);
    return true;
  }
  return false;
}

// ---------------------------------------------------------------------------
// Optional pattern detection: matmul -> (scale) -> softmax -> matmul
// ---------------------------------------------------------------------------
size_t detect_attention_patterns(const IRGraph& g) {
  size_t count = 0;
  for (const auto& n : g.nodes) {
    if (n.op != "softmax" || n.inputs.size() != 1) continue;
    const IRValue* sv = g.find_value(n.inputs[0]);
    if (!sv || sv->producer == kInvalidNode) continue;
    const IRNode* producer = g.find_node(sv->producer);
    if (!producer) continue;
    const IRNode* mm = nullptr;
    if (producer->op == "matmul" && producer->inputs.size() == 2) {
      mm = producer;
    } else if (producer->op == "scale" && !producer->inputs.empty()) {
      const IRValue* x = g.find_value(producer->inputs[0]);
      if (x && x->producer != kInvalidNode) {
        const IRNode* p2 = g.find_node(x->producer);
        if (p2 && p2->op == "matmul" && p2->inputs.size() == 2) mm = p2;
      }
    }
    if (!mm) continue;
    if (n.outputs.size() != 1) continue;
    ValueId smOut = n.outputs[0];
    bool consumed_by_matmul = false;
    for (const auto& c : g.nodes) {
      if (c.op != "matmul") continue;
      bool uses = false;
      for (ValueId in : c.inputs) {
        if (in == smOut) {
          uses = true;
          break;
        }
      }
      if (uses) {
        consumed_by_matmul = true;
        break;
      }
    }
    if (consumed_by_matmul) ++count;
  }
  return count;
}

}  // namespace

FusionStats fuse_graph(IRGraph& graph, const FusionOptions& options) {
  FusionStats stats;

  if (options.enable_matmul_add) {
    while (try_fuse_matmul_add(graph)) ++stats.fused_matmul_add;
  }
  if (options.enable_linear_activation) {
    while (try_fuse_linear_activation(graph))
      ++stats.fused_linear_activation;
  }
  if (options.enable_norm_scale_bias) {
    while (try_fold_norm_scale_bias(graph))
      ++stats.folded_norm_scale_bias;
  }
  if (options.detect_attention_patterns) {
    stats.attention_candidates = detect_attention_patterns(graph);
  }

  graph.metadata["fusion.matmul_add"] = std::to_string(stats.fused_matmul_add);
  graph.metadata["fusion.linear_activation"] =
      std::to_string(stats.fused_linear_activation);
  graph.metadata["fusion.norm_scale_bias"] =
      std::to_string(stats.folded_norm_scale_bias);
  graph.metadata["fusion.attention_candidates"] =
      std::to_string(stats.attention_candidates);
  graph.metadata["fusion.total"] = std::to_string(stats.total());
  return stats;
}

}  // namespace ir
}  // namespace qwan
