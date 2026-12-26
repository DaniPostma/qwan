#include "passes.hpp"

#include <algorithm>
#include <cmath>
#include <cstring>
#include <limits>
#include <map>
#include <set>
#include <sstream>
#include <tuple>

namespace qwan {
namespace ir {
namespace v2 {

namespace {

Diagnostic make_diag(Diagnostic::Severity sev, const std::string& code,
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

void add_error(std::vector<Diagnostic>& diags, const std::string& code,
               const std::string& msg, NodeId node = kInvalidNode,
               ValueId value = kInvalidValue) {
  diags.push_back(
      make_diag(Diagnostic::Severity::Error, code, msg, node, value));
}

void add_warning(std::vector<Diagnostic>& diags, const std::string& code,
                 const std::string& msg, NodeId node = kInvalidNode,
                 ValueId value = kInvalidValue) {
  diags.push_back(
      make_diag(Diagnostic::Severity::Warning, code, msg, node, value));
}

void add_info(std::vector<Diagnostic>& diags, const std::string& code,
              const std::string& msg, NodeId node = kInvalidNode,
              ValueId value = kInvalidValue) {
  diags.push_back(make_diag(Diagnostic::Severity::Info, code, msg, node, value));
}

bool is_power_two(int64_t v) { return v > 0 && (v & (v - 1)) == 0; }

std::string fmt_num(double v) {
  std::ostringstream ss;
  ss.precision(9);
  ss << v;
  return ss.str();
}

bool value_is_weight(const IRGraph& g, ValueId id, const IRValue*& out) {
  const IRValue* v = g.find_value(id);
  if (!v) return false;
  bool is_w = v->is_constant;
  if (!is_w && attr_get_bool(v->attrs, "is_parameter", false)) is_w = true;
  if (!is_w && attr_get_string(v->attrs, "role", "") == "weight") is_w = true;
  if (!is_w && attr_get_bool(v->attrs, "moe.expert_weight", false)) is_w = true;
  if (!is_w && v->producer != kInvalidNode) {
    const IRNode* p = g.find_node(v->producer);
    if (p) {
      if (p->op == "constant") is_w = true;
      if (p->op == "input" &&
          (attr_get_bool(p->attrs, "is_parameter", false) ||
           attr_get_bool(p->attrs, "is_param", false) ||
           attr_get_bool(p->attrs, "parameter", false))) {
        is_w = true;
      }
    }
  }
  if (is_w) out = v;
  return is_w;
}

double raw_dtype_bits(DType dt) {
  switch (dt) {
    case DType::F32: return 32.0;
    case DType::F16:
    case DType::BF16: return 16.0;
    case DType::I64: return 64.0;
    case DType::I32: return 32.0;
    case DType::I16: return 16.0;
    case DType::I8:
    case DType::U8:
    case DType::BOOL: return 8.0;
    case DType::UNKNOWN: return 32.0;
  }
  return 32.0;
}

NodeId sole_consumer(const IRGraph& g, ValueId v, bool allow_graph_output,
                     size_t* use_count = nullptr) {
  if (!allow_graph_output) {
    for (ValueId o : g.outputs) {
      if (o == v) {
        if (use_count) *use_count = 0;
        return kInvalidNode;
      }
    }
  }
  size_t uses = 0;
  NodeId found = kInvalidNode;
  for (const IRNode& n : g.nodes) {
    for (ValueId in : n.inputs) {
      if (in == v) {
        ++uses;
        found = n.id;
      }
    }
  }
  if (use_count) *use_count = uses;
  return uses == 1 ? found : kInvalidNode;
}

bool other_binary_input(const IRNode& n, ValueId cur, ValueId& other) {
  if (n.inputs.size() != 2) return false;
  if (n.inputs[0] == cur && n.inputs[1] != cur) {
    other = n.inputs[1];
    return true;
  }
  if (n.inputs[1] == cur && n.inputs[0] != cur) {
    other = n.inputs[0];
    return true;
  }
  return false;
}

// ---------------------------------------------------------------------------
// Sparsity constant inspection
// ---------------------------------------------------------------------------
struct ZeroStats {
  bool available = false;
  uint64_t total = 0;
  uint64_t zeros = 0;
  std::vector<uint64_t> row_nonzeros;
  uint64_t per_row = 0;
  uint64_t nonempty_blocks = 0;
  uint64_t total_blocks = 0;
};

bool element_is_zero(const std::vector<uint8_t>& data, size_t index,
                     DType dt) {
  switch (dt) {
    case DType::F32: {
      size_t off = index * 4;
      if (off + 4 > data.size()) return false;
      return (data[off] | data[off + 1] | data[off + 2]) == 0 &&
             (data[off + 3] & 0x7Fu) == 0;
    }
    case DType::F16:
    case DType::BF16: {
      size_t off = index * 2;
      if (off + 2 > data.size()) return false;
      return data[off] == 0 && (data[off + 1] & 0x7Fu) == 0;
    }
    case DType::I8:
    case DType::U8:
    case DType::BOOL: {
      if (index >= data.size()) return false;
      return data[index] == 0;
    }
    case DType::I16: {
      size_t off = index * 2;
      if (off + 2 > data.size()) return false;
      return data[off] == 0 && data[off + 1] == 0;
    }
    case DType::I32: {
      size_t off = index * 4;
      if (off + 4 > data.size()) return false;
      return data[off] == 0 && data[off + 1] == 0 && data[off + 2] == 0 &&
             data[off + 3] == 0;
    }
    default:
      return false;
  }
}

ZeroStats analyze_zeros(const ConstantEntry& c, const TensorType& type,
                        int64_t bro, int64_t bco) {
  ZeroStats zs;
  int64_t n = type.numel();
  if (n <= 0) return zs;
  zs.total = static_cast<uint64_t>(n);
  zs.available = true;
  if (!type.is_fully_static()) return zs;
  for (int64_t i = 0; i < n; ++i) {
    if (element_is_zero(c.data, static_cast<size_t>(i), type.dtype)) {
      ++zs.zeros;
    }
  }
  if (!type.shape.empty()) {
    int64_t cols = type.shape.back();
    if (cols > 0 && n % cols == 0) {
      zs.per_row = static_cast<uint64_t>(cols);
      zs.row_nonzeros.assign(static_cast<size_t>(n / cols), 0);
      for (int64_t i = 0; i < n; ++i) {
        if (!element_is_zero(c.data, static_cast<size_t>(i), type.dtype)) {
          zs.row_nonzeros[static_cast<size_t>(i / cols)]++;
        }
      }
    }
  }
  if (type.shape.size() == 2 && bro > 0 && bco > 0 &&
      type.shape[0] % bro == 0 && type.shape[1] % bco == 0) {
    int64_t R = type.shape[0] / bro;
    int64_t C = type.shape[1] / bco;
    zs.total_blocks = static_cast<uint64_t>(R * C);
    for (int64_t bi = 0; bi < R; ++bi) {
      for (int64_t bj = 0; bj < C; ++bj) {
        bool nonzero = false;
        for (int64_t i = 0; i < bro && !nonzero; ++i) {
          for (int64_t j = 0; j < bco; ++j) {
            int64_t idx = (bi * bro + i) * type.shape[1] + (bj * bco + j);
            if (!element_is_zero(c.data, static_cast<size_t>(idx),
                                 type.dtype)) {
              nonzero = true;
              break;
            }
          }
        }
        if (nonzero) ++zs.nonempty_blocks;
      }
    }
  }
  return zs;
}

bool check_24_exact(const ConstantEntry& c, const TensorType& type) {
  if (type.shape.empty()) return false;
  int64_t cols = type.shape.back();
  int64_t n = type.numel();
  if (cols <= 0 || cols % 4 != 0 || n <= 0) return false;
  for (int64_t row_start = 0; row_start < n; row_start += cols) {
    for (int64_t g = 0; g < cols; g += 4) {
      int nz = 0;
      for (int64_t j = 0; j < 4; ++j) {
        if (!element_is_zero(c.data, static_cast<size_t>(row_start + g + j),
                             type.dtype)) {
          ++nz;
        }
      }
      if (nz > 2) return false;
    }
  }
  return true;
}

QuantScheme scheme_from_string_local(const std::string& s, bool& ok) {
  ok = true;
  if (s == "none" || s == "float") return QuantScheme::kNone;
  if (s == "per_tensor_affine") return QuantScheme::kPerTensorAffine;
  if (s == "per_channel_affine") return QuantScheme::kPerChannelAffine;
  if (s == "per_group_affine") return QuantScheme::kPerGroupAffine;
  if (s == "per_expert_affine") return QuantScheme::kPerExpertAffine;
  if (s == "block_fp") return QuantScheme::kBlockFp;
  if (s == "per_group_symmetric") return QuantScheme::kPerGroupSymmetric;
  if (s == "per_channel_symmetric") return QuantScheme::kPerChannelSymmetric;
  if (s == "per_tensor_symmetric") return QuantScheme::kPerTensorSymmetric;
  ok = false;
  return QuantScheme::kNone;
}

std::string lower_copy(std::string s) {
  for (char& c : s) {
    if (c >= 'A' && c <= 'Z') c = char(c - 'A' + 'a');
  }
  return s;
}

bool name_looks_norm_or_bias(const std::string& name) {
  std::string n = lower_copy(name);
  return n.find("norm") != std::string::npos ||
         n.find("layernorm") != std::string::npos ||
         n.find("rmsnorm") != std::string::npos ||
         n.find("_ln") != std::string::npos || n == "ln" ||
         n.find("bias") != std::string::npos;
}

}  // namespace

// ===========================================================================
// MoE routing pass
// ===========================================================================
PassResult MoERoutingPass::run(GraphV2& graph, PassContext& context) {
  (void)context;
  PassResult result;
  IRGraph& g = graph.root;

  size_t moe_nodes = 0;
  size_t expert_weights = 0;
  size_t router_weights = 0;
  size_t shared_weights = 0;
  int64_t experts_total = 0;
  double active_frac_sum = 0.0;
  std::ostringstream plan;

  for (IRNode& node : g.nodes) {
    if (node.op == "moe_router" || node.op == "moe_layer") {
      ++moe_nodes;
      int64_t ne = attr_get_int(node.attrs, "num_experts", 0);
      int64_t tk = attr_get_int(node.attrs, "top_k", config_.default_top_k);
      if (ne <= 0) {
        add_error(result.diagnostics, "E_MOE_EXPERTS",
                  node.op + " requires positive num_experts", node.id);
        continue;
      }
      if (tk <= 0) tk = config_.default_top_k;
      if (tk > ne) {
        add_error(result.diagnostics, "E_MOE_TOP_K",
                  node.op + " top_k exceeds num_experts", node.id);
        continue;
      }
      double active = static_cast<double>(tk) / static_cast<double>(ne);
      node.attrs["moe.num_experts"] = attr_int(ne);
      node.attrs["moe.top_k"] = attr_int(tk);
      node.attrs["moe.normalize"] = attr_bool(config_.normalize_weights);
      node.attrs["moe.capacity_factor"] = attr_float(config_.capacity_factor);
      node.attrs["moe.group_by_expert"] = attr_bool(config_.group_by_expert);
      node.attrs["moe.deterministic"] = attr_bool(config_.deterministic);
      node.attrs["moe.dispatch_policy"] =
          attr_string(config_.dispatch_policy);
      experts_total += ne;
      active_frac_sum += active;

      for (size_t idx = 1; idx < node.inputs.size(); ++idx) {
        IRValue* v = g.find_value(node.inputs[idx]);
        if (!v) continue;
        if (idx == 1) {
          v->attrs["moe.router_weight"] = attr_bool(true);
          v->attrs["moe.num_experts"] = attr_int(ne);
          v->attrs["moe.top_k"] = attr_int(tk);
          ++router_weights;
        } else if (idx == 2) {
          v->attrs["moe.expert_weight"] = attr_bool(true);
          v->attrs["moe.num_experts"] = attr_int(ne);
          v->attrs["moe.top_k"] = attr_int(tk);
          v->attrs["moe.active_fraction"] = attr_float(active);
          ++expert_weights;
        } else {
          v->attrs["moe.shared_weight"] = attr_bool(true);
          ++shared_weights;
        }
      }
      plan << "node=" << node.id << ":op=" << node.op
           << ":experts=" << ne << ":top_k=" << tk
           << ":active_fraction=" << fmt_num(active) << "\n";
    } else if (node.op == "moe_expert_gemm") {
      ++moe_nodes;
      int64_t ne = attr_get_int(node.attrs, "num_experts", 0);
      if (ne <= 0 && node.inputs.size() > 1) {
        const IRValue* w = g.find_value(node.inputs[1]);
        if (w && w->type.shape.size() == 3 && w->type.shape[0] > 0)
          ne = w->type.shape[0];
      }
      int64_t tk = attr_get_int(node.attrs, "top_k", config_.default_top_k);
      if (ne <= 0) {
        add_error(result.diagnostics, "E_MOE_EXPERTS",
                  "moe_expert_gemm requires expert count", node.id);
        continue;
      }
      if (tk <= 0) tk = config_.default_top_k;
      if (tk > ne) tk = ne;
      double active = static_cast<double>(tk) / static_cast<double>(ne);
      node.attrs["moe.num_experts"] = attr_int(ne);
      node.attrs["moe.top_k"] = attr_int(tk);
      node.attrs["moe.normalize"] = attr_bool(config_.normalize_weights);
      node.attrs["moe.capacity_factor"] = attr_float(config_.capacity_factor);
      node.attrs["moe.group_by_expert"] = attr_bool(config_.group_by_expert);
      node.attrs["moe.deterministic"] = attr_bool(config_.deterministic);
      node.attrs["moe.dispatch_policy"] =
          attr_string(config_.dispatch_policy);
      experts_total += ne;
      active_frac_sum += active;
      if (node.inputs.size() > 1) {
        IRValue* v = g.find_value(node.inputs[1]);
        if (v) {
          v->attrs["moe.expert_weight"] = attr_bool(true);
          v->attrs["moe.num_experts"] = attr_int(ne);
          v->attrs["moe.top_k"] = attr_int(tk);
          v->attrs["moe.active_fraction"] = attr_float(active);
          ++expert_weights;
        }
      }
      plan << "node=" << node.id << ":op=moe_expert_gemm:experts=" << ne
           << ":top_k=" << tk << ":active_fraction=" << fmt_num(active)
           << "\n";
    } else if (node.op == "moe_combine") {
      ++moe_nodes;
      node.attrs["moe.deterministic"] = attr_bool(config_.deterministic);
      node.attrs["moe.dispatch_policy"] =
          attr_string(config_.dispatch_policy);
      if (!attr_has(node.attrs, "top_k"))
        node.attrs["moe.top_k"] = attr_int(config_.default_top_k);
      plan << "node=" << node.id
           << ":op=moe_combine:top_k="
           << attr_get_int(node.attrs, "top_k", config_.default_top_k)
           << "\n";
    }
  }

  graph.root.metadata["moe.plan"] = plan.str();
  graph.root.metadata["moe.layers"] = std::to_string(moe_nodes);
  graph.root.metadata["moe.expert_weights"] =
      std::to_string(expert_weights);
  graph.root.metadata["moe.deterministic"] =
      config_.deterministic ? "true" : "false";
  graph.root.metadata["moe.capacity_factor"] =
      fmt_num(config_.capacity_factor);

  result.changed = moe_nodes > 0;
  result.metrics["moe_nodes"] = attr_int(static_cast<int64_t>(moe_nodes));
  result.metrics["expert_weights"] =
      attr_int(static_cast<int64_t>(expert_weights));
  result.metrics["router_weights"] =
      attr_int(static_cast<int64_t>(router_weights));
  result.metrics["shared_weights"] =
      attr_int(static_cast<int64_t>(shared_weights));
  result.metrics["experts_total"] = attr_int(experts_total);
  if (moe_nodes > 0) {
    result.metrics["average_active_fraction"] =
        attr_float(active_frac_sum / static_cast<double>(moe_nodes));
  }
  result.summary = moe_nodes == 0
                       ? "no MoE ops found"
                       : "annotated " + std::to_string(moe_nodes) +
                             " MoE op(s), " +
                             std::to_string(expert_weights) +
                             " expert weight tensor(s)";
  result.ok = !has_errors(result.diagnostics);
  return result;
}

// ===========================================================================
// Sparsity pass
// ===========================================================================
PassResult SparsityPass::run(GraphV2& graph, PassContext& context) {
  (void)context;
  PassResult result;
  IRGraph& g = graph.root;

  if (config_.min_sparsity < 0.0 || config_.min_sparsity >= 1.0) {
    add_error(result.diagnostics, "E_SPARSE_CONFIG",
              "min_sparsity must be in [0,1)");
    result.ok = false;
    return result;
  }

  size_t candidates = 0;
  size_t marked = 0;
  size_t rewritten = 0;
  double saved_bytes_total = 0.0;
  std::ostringstream plan;

  // Snapshot value ids of weights so node rewrites do not invalidate scan.
  std::vector<ValueId> weight_ids;
  std::set<ValueId> seen;
  for (const IRNode& node : g.nodes) {
    for (ValueId vid : node.inputs) {
      const IRValue* v = nullptr;
      if (!value_is_weight(g, vid, v)) continue;
      if (seen.insert(vid).second) weight_ids.push_back(vid);
    }
  }
  std::sort(weight_ids.begin(), weight_ids.end());

  for (ValueId vid : weight_ids) {
    IRValue* v = g.find_value(vid);
    if (!v) continue;
    ++candidates;
    ZeroStats zs;
    const ConstantEntry* c = nullptr;
    if (v->is_constant) {
      c = g.constants.get(v->constant_id);
      if (c) zs = analyze_zeros(*c, c->type, config_.block_rows,
                                config_.block_cols);
    }
    if (!c || !zs.available) {
      add_info(result.diagnostics, "I_SPARSE_NO_DATA",
               "weight value has no constant payload; sparsity skipped",
               kInvalidNode, vid);
      continue;
    }
    if (zs.total == 0) continue;
    double zero_fraction =
        static_cast<double>(zs.zeros) / static_cast<double>(zs.total);
    double density =
        static_cast<double>(zs.total - zs.zeros) /
        static_cast<double>(zs.total);
    if (density >= 1.0) continue;

    QuantBitsInfo qb = parse_quant_attrs(v->attrs, v->type);
    double value_bits = qb.effective_bits > 0.0 ? qb.effective_bits
                                                : raw_dtype_bits(v->type.dtype);
    if (value_bits <= 0.0) value_bits = 32.0;

    bool eligible_24 = check_24_exact(*c, v->type);
    double block_ratio = 1.0;
    bool eligible_block = false;
    if (zs.total_blocks > 0) {
      block_ratio = static_cast<double>(zs.nonempty_blocks) /
                    static_cast<double>(zs.total_blocks);
      eligible_block = (1.0 - block_ratio) >= config_.min_sparsity;
    }

    std::string pattern;
    if (config_.pattern == "auto") {
      if (eligible_24) {
        pattern = "2:4";
      } else if (eligible_block &&
                 block_ratio < (1.0 - config_.min_sparsity) + 0.25) {
        pattern = "block";
      } else if (zero_fraction >= config_.min_sparsity) {
        pattern = "unstructured";
      }
    } else if (config_.pattern == "2:4") {
      if (eligible_24) pattern = "2:4";
    } else if (config_.pattern == "block") {
      if (eligible_block) pattern = "block";
    } else if (config_.pattern == "unstructured") {
      if (zero_fraction >= config_.min_sparsity) pattern = "unstructured";
    } else {
      add_error(result.diagnostics, "E_SPARSE_PATTERN",
                "unknown sparsity pattern '" + config_.pattern + "'");
      result.ok = false;
      return result;
    }
    if (pattern.empty()) continue;

    double storage_ratio = 1.0;
    uint32_t index_bits =
        (config_.index32 || (zs.total - zs.zeros) > 65535) ? 32u : 16u;
    if (pattern == "2:4") {
      storage_ratio = 0.5 + 1.0 / value_bits;  // 4-bit mask per group of 4
    } else if (pattern == "block") {
      storage_ratio = block_ratio + 0.02;
    } else {
      storage_ratio =
          density * (value_bits + static_cast<double>(index_bits)) /
          value_bits;
    }
    if (storage_ratio > 1.0) storage_ratio = 1.0;
    if (storage_ratio >= 1.0 - config_.min_bytes_saved_ratio) {
      add_info(result.diagnostics, "I_SPARSE_NOT_BENEFICIAL",
               "sparse layout does not save enough bytes for value",
               kInvalidNode, vid);
      continue;
    }

    v->attrs["sparse.pattern"] = attr_string(pattern);
    v->attrs["sparse.density"] = attr_float(density);
    v->attrs["sparse.zero_fraction"] = attr_float(zero_fraction);
    v->attrs["sparse.storage_ratio"] = attr_float(storage_ratio);
    v->attrs["sparse.nnz"] =
        attr_int(static_cast<int64_t>(zs.total - zs.zeros));
    v->attrs["sparse.index_bits"] = attr_int(index_bits);
    uint64_t dense_bytes = v->type.byte_size();
    double saved = static_cast<double>(dense_bytes) * (1.0 - storage_ratio);
    if (saved > 0.0) saved_bytes_total += saved;
    ++marked;
    plan << "value=" << vid << ":name=" << v->name << ":pattern=" << pattern
         << ":density=" << fmt_num(density)
         << ":zero_fraction=" << fmt_num(zero_fraction)
         << ":storage_ratio=" << fmt_num(storage_ratio)
         << ":nnz=" << (zs.total - zs.zeros) << "\n";

    // Propagate annotations to consumers; optionally rewrite ops.
    for (IRNode& node : g.nodes) {
      bool consumes = false;
      for (ValueId in : node.inputs) {
        if (in == vid) {
          consumes = true;
          break;
        }
      }
      if (!consumes) continue;
      node.attrs["sparse.candidate"] = attr_bool(true);
      node.attrs["sparse.pattern"] = attr_string(pattern);
      node.attrs["sparse.density"] = attr_float(density);
      node.attrs["sparse.storage_ratio"] = attr_float(storage_ratio);
      node.attrs["sparse.index_bits"] = attr_int(index_bits);
      if (pattern == "block") {
        node.attrs["sparse.block_shape"] =
            attr_ints({config_.block_rows, config_.block_cols});
      }
      if (config_.rewrite_consumers) {
        if (node.op == "linear" || node.op == "matmul") {
          node.op = node.op == "linear" ? "sparse_linear" : "sparse_matmul";
          node.attrs["sparse.rewritten"] = attr_bool(true);
          node.attrs["pattern"] = attr_string(pattern);
          node.attrs["density"] = attr_float(density);
          if (pattern == "block") {
            node.attrs["block_shape"] =
                attr_ints({config_.block_rows, config_.block_cols});
          }
          ++rewritten;
          result.changed = true;
        }
      }
    }
  }

  result.changed = (marked > 0) || (rewritten > 0);
  graph.root.metadata["sparse.plan"] = plan.str();
  graph.root.metadata["sparse.candidates"] = std::to_string(candidates);
  graph.root.metadata["sparse.tensors"] = std::to_string(marked);
  graph.root.metadata["sparse.rewritten_ops"] = std::to_string(rewritten);
  graph.root.metadata["sparse.saved_bytes"] = fmt_num(saved_bytes_total);

  result.metrics["candidates"] =
      attr_int(static_cast<int64_t>(candidates));
  result.metrics["sparse_tensors"] = attr_int(static_cast<int64_t>(marked));
  result.metrics["rewritten_ops"] =
      attr_int(static_cast<int64_t>(rewritten));
  result.metrics["saved_bytes"] = attr_float(saved_bytes_total);
  result.summary = marked == 0
                       ? "no sparse weights marked"
                       : "marked " + std::to_string(marked) +
                             " sparse weight(s), rewrote " +
                             std::to_string(rewritten) + " op(s)";
  result.ok = !has_errors(result.diagnostics);
  return result;
}

// ===========================================================================
// Kernel fusion pass
// ===========================================================================
PassResult KernelFusionPass::run(GraphV2& graph, PassContext& context) {
  (void)context;
  PassResult result;
  IRGraph& g = graph.root;

  size_t fused_mm_add = 0;
  size_t fused_lin_act = 0;
  size_t fused_add_norm = 0;
  size_t hints = 0;

  bool progress = true;
  size_t guard = 0;
  const size_t max_iters = 4 * g.nodes.size() + 32;
  while (progress && guard++ < max_iters) {
    progress = false;
    for (size_t i = 0; i < g.nodes.size(); ++i) {
      IRNode& node = g.nodes[i];
      if (config_.enable_matmul_add && node.op == "matmul" &&
          node.inputs.size() == 2 && node.outputs.size() == 1) {
        ValueId mm_out = node.outputs[0];
        NodeId add_id = sole_consumer(g, mm_out, false);
        if (add_id != kInvalidNode && add_id < g.nodes.size()) {
          IRNode& add = g.nodes[add_id];
          ValueId bias = kInvalidValue;
          if (add.op == "add" && add.outputs.size() == 1 &&
              other_binary_input(add, mm_out, bias)) {
            const IRValue* bv = g.find_value(bias);
            const IRValue* ov = g.find_value(add.outputs[0]);
            bool bias_ok = bv && ov;
            if (bias_ok) {
              bias_ok = bv->type.shape.size() <= 1 ||
                        is_broadcastable_to(bv->type.shape, ov->type.shape);
            }
            if (bias_ok) {
              ValueId add_out = add.outputs[0];
              node.op = "linear";
              node.inputs = {node.inputs[0], node.inputs[1], bias};
              node.outputs = {add_out};
              node.flags |= kNodeFused;
              node.attrs["fusion.pattern"] = attr_string("matmul_add");
              node.attrs["fusion.kernel"] = attr_string("linear_bias");
              node.attrs["fusion.absorbed"] = attr_int(1);
              if (mm_out != add_out && mm_out < g.values.size())
                g.values[mm_out].producer = kInvalidNode;
              if (add_out < g.values.size()) g.values[add_out].producer = node.id;
              g.remove_nodes({add_id});
              ++fused_mm_add;
              progress = true;
              break;
            }
          }
        }
      }
      if (config_.enable_linear_activation && node.op == "linear" &&
          node.outputs.size() == 1 &&
          (node.inputs.size() == 2 || node.inputs.size() == 3)) {
        ValueId lin_out = node.outputs[0];
        NodeId act_id = sole_consumer(g, lin_out, false);
        if (act_id != kInvalidNode && act_id < g.nodes.size()) {
          IRNode& act = g.nodes[act_id];
          if ((act.op == "relu" || act.op == "gelu" || act.op == "silu") &&
              act.inputs.size() == 1 && act.outputs.size() == 1 &&
              act.inputs[0] == lin_out) {
            ValueId act_out = act.outputs[0];
            node.op = "fused_linear_activation";
            node.outputs = {act_out};
            node.flags |= kNodeFused;
            node.attrs["activation"] = attr_string(act.op);
            node.attrs["fusion.pattern"] = attr_string("linear_activation");
            node.attrs["fusion.kernel"] = attr_string("linear_" + act.op);
            node.attrs["fusion.absorbed"] = attr_int(1);
            if (lin_out != act_out && lin_out < g.values.size())
              g.values[lin_out].producer = kInvalidNode;
            if (act_out < g.values.size())
              g.values[act_out].producer = node.id;
            g.remove_nodes({act_id});
            ++fused_lin_act;
            progress = true;
            break;
          }
        }
      }
      if (config_.enable_add_norm &&
          (node.op == "add" || node.op == "residual_add") &&
          node.inputs.size() == 2 && node.outputs.size() == 1) {
        ValueId add_out = node.outputs[0];
        NodeId norm_id = sole_consumer(g, add_out, false);
        if (norm_id != kInvalidNode && norm_id < g.nodes.size()) {
          IRNode& norm = g.nodes[norm_id];
          if ((norm.op == "layernorm" || norm.op == "rmsnorm") &&
              norm.inputs.size() >= 1 && norm.inputs.size() <= 3 &&
              norm.outputs.size() == 1 && norm.inputs[0] == add_out) {
            ValueId norm_out = norm.outputs[0];
            std::vector<ValueId> new_inputs = {node.inputs[0], node.inputs[1]};
            for (size_t k = 1; k < norm.inputs.size(); ++k)
              new_inputs.push_back(norm.inputs[k]);
            std::string norm_kind = norm.op;
            AttrMap norm_attrs = norm.attrs;
            node.op = "fused_add_norm";
            node.inputs = new_inputs;
            node.outputs = {norm_out};
            node.flags |= kNodeFused;
            node.attrs = norm_attrs;
            node.attrs["norm"] = attr_string(norm_kind);
            if (!attr_has(node.attrs, "epsilon"))
              node.attrs["epsilon"] = attr_float(1e-5);
            node.attrs["fusion.pattern"] = attr_string("add_norm");
            node.attrs["fusion.kernel"] = attr_string("add_" + norm_kind);
            node.attrs["fusion.absorbed"] = attr_int(1);
            if (add_out < g.values.size())
              g.values[add_out].producer = kInvalidNode;
            if (norm_out < g.values.size())
              g.values[norm_out].producer = node.id;
            g.remove_nodes({norm_id});
            ++fused_add_norm;
            progress = true;
            break;
          }
        }
      }
    }
  }

  // Non-rewriting hints: dequantize feeding linear/matmul and attention ops.
  if (config_.detect_dequant_linear || config_.detect_attention_block) {
    for (IRNode& node : g.nodes) {
      if (config_.detect_dequant_linear &&
          (node.op == "linear" || node.op == "matmul" ||
           node.op == "fused_linear_activation")) {
        for (ValueId in : node.inputs) {
          const IRValue* v = g.find_value(in);
          if (!v || v->producer == kInvalidNode) continue;
          const IRNode* p = g.find_node(v->producer);
          if (p && p->op == "dequantize") {
            node.attrs["fusion.hint"] = attr_string("dequant_in_loop");
            ++hints;
          }
        }
      }
      if (config_.detect_attention_block &&
          (node.op == "attention" ||
           node.op == "scaled_dot_product_attention" ||
           node.op == "fused_attention")) {
        node.attrs["fusion.hint"] = attr_string("attention_block");
        ++hints;
      }
    }
  }

  if (config_.remove_dead) remove_dead_nodes(g);

  // Assign deterministic kernel ids after compaction.
  uint32_t next_kernel = 1;
  std::ostringstream plan;
  for (IRNode& node : g.nodes) {
    if (!attr_has(node.attrs, "fusion.pattern")) continue;
    node.attrs["fusion.kernel_id"] = attr_int(next_kernel);
    plan << "kernel=" << next_kernel
         << ":pattern=" << attr_get_string(node.attrs, "fusion.pattern")
         << ":node=" << node.id << ":op=" << node.op
         << ":name=" << node.name
         << ":kernel_name=" << attr_get_string(node.attrs, "fusion.kernel")
         << ":absorbed=" << attr_get_int(node.attrs, "fusion.absorbed", 0)
         << "\n";
    ++next_kernel;
  }
  uint32_t kernel_count = next_kernel - 1;
  graph.root.metadata["fusion.plan"] = plan.str();
  graph.root.metadata["fusion.kernel_count"] =
      std::to_string(kernel_count);
  graph.root.metadata["fusion.hints"] = std::to_string(hints);

  result.changed = (fused_mm_add + fused_lin_act + fused_add_norm) > 0;
  result.metrics["fused_matmul_add"] =
      attr_int(static_cast<int64_t>(fused_mm_add));
  result.metrics["fused_linear_activation"] =
      attr_int(static_cast<int64_t>(fused_lin_act));
  result.metrics["fused_add_norm"] =
      attr_int(static_cast<int64_t>(fused_add_norm));
  result.metrics["kernel_count"] =
      attr_int(static_cast<int64_t>(kernel_count));
  result.metrics["hints"] = attr_int(static_cast<int64_t>(hints));
  result.summary = "fused " + std::to_string(fused_mm_add) + " matmul+add, " +
                   std::to_string(fused_lin_act) + " linear+act, " +
                   std::to_string(fused_add_norm) + " add+norm; " +
                   std::to_string(hints) + " hint(s)";
  result.ok = !has_errors(result.diagnostics);
  return result;
}

// ===========================================================================
// Quantization plan
// ===========================================================================
QuantizationPlan compute_quantization_plan(const GraphV2& graph,
                                           const QuantizationConfig& config) {
  QuantizationPlan plan;
  const IRGraph& g = graph.root;
  std::set<ValueId> seen;
  for (const IRNode& node : g.nodes) {
    for (ValueId vid : node.inputs) {
      const IRValue* v = nullptr;
      if (!value_is_weight(g, vid, v)) continue;
      if (!seen.insert(vid).second) continue;

      QuantPlanEntry e;
      e.value = vid;
      e.name = v->name;
      e.consumer_op = node.op;
      double params = static_cast<double>(v->type.numel());
      if (params < 0.0) params = 0.0;

      bool explicit_scheme = false;
      QuantScheme scheme = config.weight_scheme;
      uint32_t bits = config.weight_bits;
      std::string scheme_override =
          attr_get_string(v->attrs, "quant.scheme", "");
      if (!scheme_override.empty()) {
        bool ok = false;
        QuantScheme s = scheme_from_string_local(scheme_override, ok);
        if (ok) {
          scheme = s;
          explicit_scheme = true;
          if (attr_has(v->attrs, "quant.bits"))
            bits = static_cast<uint32_t>(
                std::max<int64_t>(1, attr_get_int(v->attrs, "quant.bits",
                                                  config.weight_bits)));
        }
      }
      if (!explicit_scheme) {
        auto it = config.op_schemes.find(node.op);
        if (it != config.op_schemes.end()) scheme = it->second;
        auto bit = config.op_bits.find(node.op);
        if (bit != config.op_bits.end()) bits = bit->second;
      }

      bool keep_float = false;
      if (!explicit_scheme) {
        if (config.keep_norms_float &&
            (node.op == "layernorm" || node.op == "rmsnorm" ||
             node.op == "batch_norm" || name_looks_norm_or_bias(e.name) ||
             v->type.shape.size() < 2)) {
          keep_float = true;
        }
        if (config.keep_embeddings && node.op == "embedding")
          keep_float = true;
        if (config.keep_lm_head) {
          std::string n = lower_copy(e.name);
          if (node.op == "linear" &&
              (n.find("lm_head") != std::string::npos ||
               n.find("output_head") != std::string::npos))
            keep_float = true;
        }
      }
      if (keep_float) scheme = QuantScheme::kNone;

      double raw_bits = raw_dtype_bits(v->type.dtype);
      if (params > 0.0)
        e.dense_bytes = static_cast<uint64_t>(std::ceil(params * raw_bits / 8.0));

      if (scheme == QuantScheme::kNone) {
        e.quantized = false;
        e.scheme = "none";
        e.scheme_code = 0;
        e.bits = static_cast<uint32_t>(raw_bits);
        e.effective_bits = raw_bits;
        e.quant_bytes = e.dense_bytes;
        e.symmetric = true;
        e.scale_format = "none";
        e.zero_format = "none";
      } else {
        e.quantized = true;
        e.scheme = quant_scheme_name(scheme);
        e.scheme_code = static_cast<uint32_t>(scheme);
        if (bits < 4 && !config.allow_sub_4bit) bits = 4;
        if (bits != 2 && bits != 3 && bits != 4 && bits != 8 && bits != 16)
          bits = 4;
        e.bits = bits;
        bool group = quant_scheme_is_group(scheme);
        e.group_size = group ? config.group_size : 0;
        int64_t rank = static_cast<int64_t>(v->type.shape.size());
        if (group) e.axis = rank > 0 ? rank - 1 : 0;
        else if (scheme == QuantScheme::kPerChannelAffine ||
                 scheme == QuantScheme::kPerChannelSymmetric)
          e.axis = rank > 0 ? rank - 1 : 0;
        else e.axis = 0;
        e.symmetric = !quant_scheme_has_zero_points(scheme);
        e.scale_format = config.scale_format == "f16" ? "f16" : "f32";
        e.scale_bits = e.scale_format == "f16" ? 16u : 32u;
        if (e.symmetric) {
          e.zero_format = "none";
          e.zero_bits = 0;
        } else {
          std::string zf = config.zero_format;
          if (zf != "i8" && zf != "i16" && zf != "i32") zf = "i8";
          e.zero_format = zf;
          e.zero_bits = zf == "i8" ? 8u : (zf == "i16" ? 16u : 32u);
        }
        uint64_t scale_count = 1;
        double rows = 1.0, cols = params;
        if (rank >= 1) cols = v->type.shape.back() > 0
                                  ? static_cast<double>(v->type.shape.back())
                                  : params;
        if (rank >= 2) {
          rows = 1.0;
          bool dyn = false;
          for (int64_t d = 0; d + 1 < rank; ++d) {
            if (v->type.shape[static_cast<size_t>(d)] <= 0) {
              dyn = true;
              break;
            }
            rows *= static_cast<double>(
                v->type.shape[static_cast<size_t>(d)]);
          }
          if (dyn) rows = cols > 0.0 ? params / cols : 1.0;
        }
        if (group) {
          double gsz = static_cast<double>(std::max<int64_t>(1, config.group_size));
          double per_row = std::ceil(cols / gsz);
          scale_count = static_cast<uint64_t>(std::max(1.0, rows * per_row));
        } else if (scheme == QuantScheme::kPerChannelAffine ||
                   scheme == QuantScheme::kPerChannelSymmetric ||
                   scheme == QuantScheme::kPerExpertAffine) {
          scale_count = rank > 0 && v->type.shape[static_cast<size_t>(e.axis)] > 0
                            ? static_cast<uint64_t>(
                                  v->type.shape[static_cast<size_t>(e.axis)])
                            : 1;
        } else {
          scale_count = 1;
        }
        uint64_t data_bytes =
            params > 0.0
                ? static_cast<uint64_t>(std::ceil(params * e.bits / 8.0))
                : 0;
        uint64_t scale_bytes =
            scale_count * (e.scale_bits / 8u);
        uint64_t zp_bytes = scale_count * (e.zero_bits / 8u);
        e.quant_bytes = data_bytes + scale_bytes + zp_bytes;
        if (params > 0.0) {
          e.effective_bits =
              static_cast<double>(e.quant_bytes) * 8.0 / params;
        } else {
          e.effective_bits = static_cast<double>(e.bits);
        }
      }
      plan.entries.push_back(e);
      plan.total_dense_bytes += static_cast<double>(e.dense_bytes);
      plan.total_quant_bytes += static_cast<double>(e.quant_bytes);
      if (e.quantized) ++plan.quantized_count;
      else ++plan.float_count;
    }
  }
  if (plan.total_quant_bytes > 0.0) {
    // Effective bits weighted by dense bytes (float tensors at raw bits).
    double weighted = 0.0, weight = 0.0;
    for (const auto& e : plan.entries) {
      weighted += e.effective_bits * static_cast<double>(e.dense_bytes);
      weight += static_cast<double>(e.dense_bytes);
    }
    if (weight > 0.0) plan.effective_bits = weighted / weight;
  }
  return plan;
}

std::vector<QuantPlanEntry> collect_quant_plan(const GraphV2& graph) {
  std::vector<QuantPlanEntry> out;
  const IRGraph& g = graph.root;
  for (const IRValue& v : g.values) {
    if (!attr_has(v.attrs, "quant.scheme")) continue;
    QuantPlanEntry e;
    e.value = v.id;
    e.name = v.name;
    e.consumer_op = attr_get_string(v.attrs, "quant.consumer_op", "");
    e.scheme = attr_get_string(v.attrs, "quant.scheme", "none");
    e.scheme_code = static_cast<uint32_t>(
        attr_get_int(v.attrs, "quant.scheme_code", 0));
    e.quantized = e.scheme_code != 0;
    e.bits = static_cast<uint32_t>(attr_get_int(v.attrs, "quant.bits", 0));
    e.group_size = attr_get_int(v.attrs, "quant.group_size", 0);
    e.axis = attr_get_int(v.attrs, "quant.axis", 0);
    e.symmetric = attr_get_bool(v.attrs, "quant.symmetric", true);
    e.scale_format = attr_get_string(v.attrs, "quant.scale_format", "none");
    e.zero_format = attr_get_string(v.attrs, "quant.zero_format", "none");
    e.scale_bits = static_cast<uint32_t>(
        attr_get_int(v.attrs, "quant.scale_bits", 0));
    e.zero_bits = static_cast<uint32_t>(
        attr_get_int(v.attrs, "quant.zero_bits", 0));
    e.effective_bits = attr_get_float(v.attrs, "quant.effective_bits", 0.0);
    e.dense_bytes = static_cast<uint64_t>(
        std::max<int64_t>(0, attr_get_int(v.attrs, "quant.dense_bytes", 0)));
    e.quant_bytes = static_cast<uint64_t>(
        std::max<int64_t>(0, attr_get_int(v.attrs, "quant.quant_bytes", 0)));
    out.push_back(e);
  }
  std::sort(out.begin(), out.end(),
            [](const QuantPlanEntry& a, const QuantPlanEntry& b) {
              return a.value < b.value;
            });
  return out;
}

PassResult QuantizationPlanPass::run(GraphV2& graph, PassContext& context) {
  (void)context;
  PassResult result;
  QuantizationConfig cfg = config_;

  if (!is_power_two(cfg.group_size) || cfg.group_size < 2 ||
      cfg.group_size > 4096) {
    add_error(result.diagnostics, "E_QUANT_GROUP",
              "group_size must be a power of two in [2,4096]");
    result.ok = false;
    return result;
  }
  if (cfg.scale_format != "f32" && cfg.scale_format != "f16") {
    add_error(result.diagnostics, "E_QUANT_SCALE_FORMAT",
              "scale_format must be 'f32' or 'f16'");
    result.ok = false;
    return result;
  }
  if (cfg.zero_format != "none" && cfg.zero_format != "i8" &&
      cfg.zero_format != "i16" && cfg.zero_format != "i32") {
    add_error(result.diagnostics, "E_QUANT_ZERO_FORMAT",
              "zero_format must be none|i8|i16|i32");
    result.ok = false;
    return result;
  }
  if (!quant_scheme_valid(static_cast<uint32_t>(cfg.weight_scheme))) {
    add_error(result.diagnostics, "E_QUANT_SCHEME",
              "invalid quantization scheme");
    result.ok = false;
    return result;
  }
  if (cfg.weight_bits < 4 && !cfg.allow_sub_4bit) {
    add_warning(result.diagnostics, "W_QUANT_SUB4_FALLBACK",
                "weight_bits < 4 requires allow_sub_4bit; clamped to 4");
    cfg.weight_bits = 4;
  }
  if (cfg.weight_bits != 2 && cfg.weight_bits != 3 &&
      cfg.weight_bits != 4 && cfg.weight_bits != 8 &&
      cfg.weight_bits != 16) {
    add_error(result.diagnostics, "E_QUANT_BITS",
              "weight_bits must be one of 2,3,4,8,16");
    result.ok = false;
    return result;
  }

  QuantizationPlan plan = compute_quantization_plan(graph, cfg);
  IRGraph& g = graph.root;
  std::ostringstream plan_text;

  for (const QuantPlanEntry& e : plan.entries) {
    IRValue* v = g.find_value(e.value);
    if (!v) continue;
    v->attrs["quant.consumer_op"] = attr_string(e.consumer_op);
    v->attrs["quant.scheme"] = attr_string(e.scheme);
    v->attrs["quant.scheme_code"] = attr_int(e.scheme_code);
    v->attrs["quant.bits"] = attr_int(e.bits);
    v->attrs["quant.group_size"] = attr_int(e.group_size);
    v->attrs["quant.axis"] = attr_int(e.axis);
    v->attrs["quant.symmetric"] = attr_bool(e.symmetric);
    v->attrs["quant.scale_format"] = attr_string(e.scale_format);
    v->attrs["quant.zero_format"] = attr_string(e.zero_format);
    v->attrs["quant.scale_bits"] = attr_int(e.scale_bits);
    v->attrs["quant.zero_bits"] = attr_int(e.zero_bits);
    v->attrs["quant.effective_bits"] = attr_float(e.effective_bits);
    v->attrs["quant.dense_bytes"] = attr_int(static_cast<int64_t>(e.dense_bytes));
    v->attrs["quant.quant_bytes"] = attr_int(static_cast<int64_t>(e.quant_bytes));
    v->attrs["quant.quantized"] = attr_bool(e.quantized);

    for (IRNode& node : g.nodes) {
      bool consumes = false;
      for (ValueId in : node.inputs) {
        if (in == e.value) {
          consumes = true;
          break;
        }
      }
      if (!consumes) continue;
      node.attrs["quant.has_quantized_weight"] = attr_bool(e.quantized);
      node.attrs["quant.last_scheme"] = attr_string(e.scheme);
      node.attrs["quant.last_effective_bits"] = attr_float(e.effective_bits);
    }
    plan_text << "value=" << e.value << ":name=" << e.name
              << ":op=" << e.consumer_op << ":scheme=" << e.scheme
              << ":code=" << e.scheme_code << ":bits=" << e.bits
              << ":group=" << e.group_size << ":axis=" << e.axis
              << ":scale=" << e.scale_format << ":zero=" << e.zero_format
              << ":effective_bits=" << fmt_num(e.effective_bits)
              << ":dense_bytes=" << e.dense_bytes
              << ":quant_bytes=" << e.quant_bytes << "\n";
  }

  g.metadata["quant.plan"] = plan_text.str();
  g.metadata["quant.total_dense_bytes"] = fmt_num(plan.total_dense_bytes);
  g.metadata["quant.total_quant_bytes"] = fmt_num(plan.total_quant_bytes);
  g.metadata["quant.effective_bits"] = fmt_num(plan.effective_bits);
  g.metadata["quant.quantized_tensors"] =
      std::to_string(plan.quantized_count);
  g.metadata["quant.float_tensors"] = std::to_string(plan.float_count);
  g.metadata["quant.weight_scheme"] =
      quant_scheme_name(cfg.weight_scheme);
  g.metadata["quant.weight_bits"] = std::to_string(cfg.weight_bits);

  result.changed = !plan.entries.empty();
  result.metrics["quantized_tensors"] =
      attr_int(static_cast<int64_t>(plan.quantized_count));
  result.metrics["float_tensors"] =
      attr_int(static_cast<int64_t>(plan.float_count));
  result.metrics["total_dense_bytes"] = attr_float(plan.total_dense_bytes);
  result.metrics["total_quant_bytes"] = attr_float(plan.total_quant_bytes);
  result.metrics["effective_bits"] = attr_float(plan.effective_bits);
  result.summary = "planned " + std::to_string(plan.quantized_count) +
                   " quantized / " + std::to_string(plan.float_count) +
                   " float weight tensor(s)";
  result.ok = !has_errors(result.diagnostics);
  return result;
}

// ===========================================================================
// Layout plan
// ===========================================================================
LayoutPlan compute_layout_plan(const GraphV2& graph,
                               const LayoutConfig& config) {
  LayoutPlan plan;
  const IRGraph& g = graph.root;

  std::vector<NodeId> order;
  if (!g.toposort(order, nullptr)) {
    order.clear();
    for (const IRNode& n : g.nodes) order.push_back(n.id);
  }
  std::map<NodeId, size_t> order_pos;
  for (size_t i = 0; i < order.size(); ++i) order_pos[order[i]] = i;

  // Reachability and liveness.
  std::set<ValueId> reachable;
  for (ValueId v : g.inputs) reachable.insert(v);
  for (ValueId v : g.outputs) reachable.insert(v);
  std::map<ValueId, size_t> start_pos;
  std::map<ValueId, size_t> last_use;
  for (size_t i = 0; i < order.size(); ++i) {
    const IRNode* n = g.find_node(order[i]);
    if (!n) continue;
    for (ValueId in : n->inputs) {
      reachable.insert(in);
      last_use[in] = std::max(last_use[in], i);
    }
    for (ValueId out : n->outputs) {
      reachable.insert(out);
      auto it = start_pos.find(out);
      if (it == start_pos.end() || i < it->second) start_pos[out] = i;
    }
  }
  size_t end_pos = order.size();
  for (ValueId o : g.outputs) last_use[o] = std::max(last_use[o], end_pos);
  for (ValueId i : g.inputs) {
    if (!start_pos.count(i)) start_pos[i] = 0;
  }
  for (const IRValue& v : g.values) {
    if (!start_pos.count(v.id)) start_pos[v.id] = 0;
  }

  std::set<ValueId> weight_set;
  for (const IRNode& node : g.nodes) {
    for (ValueId in : node.inputs) {
      const IRValue* v = nullptr;
      if (value_is_weight(g, in, v)) weight_set.insert(in);
    }
  }
  for (const IRValue& v : g.values) {
    const IRValue* tmp = nullptr;
    if (value_is_weight(g, v.id, tmp)) weight_set.insert(v.id);
  }

  // Assign values in id order, weights first.
  std::vector<ValueId> ids;
  ids.reserve(g.values.size());
  for (const IRValue& v : g.values) ids.push_back(v.id);
  std::sort(ids.begin(), ids.end());

  std::map<ValueId, LayoutEntry> entries;
  uint64_t weight_offset = 0;
  size_t weight_index = 0;
  for (ValueId id : ids) {
    const IRValue* v = g.find_value(id);
    if (!v) continue;
    if (!weight_set.count(id)) continue;
    LayoutEntry e;
    e.value = id;
    e.name = v->name;
    e.region = "weights";
    int64_t qbytes = attr_get_int(v->attrs, "quant.quant_bytes", 0);
    uint64_t size = qbytes > 0 ? static_cast<uint64_t>(qbytes)
                               : v->type.byte_size();
    e.dynamic_size = v->type.has_dynamic_dim() && qbytes <= 0;
    uint32_t align = config.weight_alignment ? config.weight_alignment : 64;
    if (align < 1) align = 1;
    weight_offset = (weight_offset + align - 1) / align * align;
    e.alignment = align;
    e.offset = weight_offset;
    e.size_bytes = size;
    weight_offset += size;
    weight_offset = (weight_offset + align - 1) / align * align;
    e.device = v->type.device.empty() ? config.default_device
                                      : v->type.device;
    bool col = config.column_major_weights && v->type.shape.size() >= 2;
    e.layout = col ? "column_major" : "row_major";
    e.layout_code = col ? 1 : 0;
    e.packed = attr_get_bool(v->attrs, "quant.quantized", false);
    e.constant = v->is_constant;
    e.slot = -1;
    uint32_t bw_class = 1;
    if (size < 4096) bw_class = 1;
    else if (size < 65536) bw_class = 2;
    else if (size < 1048576) bw_class = 3;
    else if (size < 16777216) bw_class = 4;
    else bw_class = 5;
    e.bandwidth_class = bw_class;
    e.prefetch_priority = static_cast<int64_t>(weight_index);
    ++weight_index;
    entries[id] = e;
  }
  plan.weights_bytes = weight_offset;
  uint64_t align_base = config.alignment ? config.alignment : 64;
  if (align_base < 1) align_base = 1;
  plan.activation_base =
      (plan.weights_bytes + align_base - 1) / align_base * align_base;

  struct SlotInfo {
    uint64_t rel_offset = 0;
    uint64_t max_size = 0;
    size_t free_after = 0;
    bool used = false;
  };
  std::vector<SlotInfo> slots;
  uint64_t act_end = 0;

  struct ActCandidate {
    size_t start = 0;
    size_t last = 0;
    ValueId id = kInvalidValue;
    uint64_t size = 0;
    bool dynamic = false;
  };
  std::vector<ActCandidate> act;
  for (ValueId id : ids) {
    if (weight_set.count(id) || !reachable.count(id)) continue;
    const IRValue* v = g.find_value(id);
    if (!v) continue;
    uint64_t size = v->type.byte_size();
    bool dynamic = v->type.has_dynamic_dim();
    if (dynamic || size == 0) {
      dynamic = true;
      std::vector<int64_t> shp = v->type.shape;
      int64_t prod = 1;
      for (int64_t& d : shp) {
        if (d < 0) d = 1;
        if (d > 0 && prod <= std::numeric_limits<int64_t>::max() / d)
          prod *= d;
        else prod = 0;
      }
      uint32_t esz = dtype_size(v->type.dtype);
      if (esz == 0) esz = 4;
      size = static_cast<uint64_t>(prod) * esz;
      if (size == 0) size = 4;
    }
    ActCandidate c;
    c.start = start_pos[id];
    auto lu = last_use.find(id);
    c.last = lu == last_use.end() ? c.start : std::max(lu->second, c.start);
    c.id = id;
    c.size = size;
    c.dynamic = dynamic;
    act.push_back(c);
  }
  std::sort(act.begin(), act.end(), [](const ActCandidate& a,
                                       const ActCandidate& b) {
    if (a.start != b.start) return a.start < b.start;
    return a.id < b.id;
  });

  for (const ActCandidate& c : act) {
    LayoutEntry e;
    e.value = c.id;
    const IRValue* v = g.find_value(c.id);
    e.name = v ? v->name : std::string();
    e.region = "activation";
    e.layout = "row_major";
    e.layout_code = 0;
    e.device = (v && !v->type.device.empty()) ? v->type.device
                                              : config.default_device;
    e.alignment = align_base;
    e.size_bytes = c.size;
    e.dynamic_size = c.dynamic;
    e.constant = false;
    e.packed = false;
    e.bandwidth_class = 16;
    e.prefetch_priority = 1000000 + static_cast<int64_t>(c.id);
    int chosen = -1;
    if (config.slot_reuse) {
      for (size_t s = 0; s < slots.size(); ++s) {
        if (slots[s].used && slots[s].free_after < c.start &&
            slots[s].max_size >= c.size) {
          chosen = static_cast<int>(s);
          break;
        }
      }
    }
    if (chosen < 0) {
      SlotInfo si;
      uint64_t rel =
          (act_end + align_base - 1) / align_base * align_base;
      si.rel_offset = rel;
      si.max_size = c.size;
      si.free_after = c.last;
      si.used = true;
      act_end = rel + c.size;
      slots.push_back(si);
      chosen = static_cast<int>(slots.size() - 1);
    } else {
      slots[static_cast<size_t>(chosen)].free_after =
          std::max(slots[static_cast<size_t>(chosen)].free_after, c.last);
    }
    e.slot = chosen;
    e.offset = plan.activation_base +
               slots[static_cast<size_t>(chosen)].rel_offset;
    entries[c.id] = e;
  }

  plan.activation_bytes =
      (act_end + align_base - 1) / align_base * align_base;
  plan.peak_bytes = plan.activation_base + plan.activation_bytes;
  plan.slot_count = slots.size();

  for (ValueId id : ids) {
    auto it = entries.find(id);
    if (it != entries.end()) {
      plan.entries.push_back(it->second);
    } else {
      LayoutEntry e;
      e.value = id;
      const IRValue* v = g.find_value(id);
      e.name = v ? v->name : std::string();
      e.region = "none";
      e.layout = "row_major";
      e.layout_code = 0;
      e.device = v ? v->type.device : config.default_device;
      e.alignment = align_base;
      e.offset = 0;
      e.size_bytes = 0;
      e.slot = -1;
      e.constant = v ? v->is_constant : false;
      plan.entries.push_back(e);
    }
  }
  return plan;
}

std::vector<LayoutEntry> collect_layout_plan(const GraphV2& graph) {
  std::vector<LayoutEntry> out;
  const IRGraph& g = graph.root;
  for (const IRValue& v : g.values) {
    if (!attr_has(v.attrs, "layout.region")) continue;
    LayoutEntry e;
    e.value = v.id;
    e.name = v.name;
    e.region = attr_get_string(v.attrs, "layout.region", "none");
    e.layout = attr_get_string(v.attrs, "layout", "row_major");
    e.layout_code = static_cast<int32_t>(attr_get_int(v.attrs, "layout.code", 0));
    e.device = attr_get_string(v.attrs, "layout.device", "cpu");
    e.alignment = static_cast<uint32_t>(
        attr_get_int(v.attrs, "layout.alignment", 64));
    e.offset = static_cast<uint64_t>(
        std::max<int64_t>(0, attr_get_int(v.attrs, "layout.offset", 0)));
    e.size_bytes = static_cast<uint64_t>(
        std::max<int64_t>(0, attr_get_int(v.attrs, "layout.size_bytes", 0)));
    e.slot = static_cast<int32_t>(attr_get_int(v.attrs, "layout.slot", -1));
    e.packed = attr_get_bool(v.attrs, "layout.packed", false);
    e.constant = attr_get_bool(v.attrs, "layout.constant", false);
    e.dynamic_size = attr_get_bool(v.attrs, "layout.dynamic_size", false);
    e.bandwidth_class = static_cast<uint32_t>(
        std::max<int64_t>(0, attr_get_int(v.attrs, "layout.bandwidth_class", 0)));
    e.prefetch_priority = attr_get_int(v.attrs, "layout.prefetch_priority", -1);
    out.push_back(e);
  }
  std::sort(out.begin(), out.end(),
            [](const LayoutEntry& a, const LayoutEntry& b) {
              return a.value < b.value;
            });
  return out;
}

PassResult LayoutPass::run(GraphV2& graph, PassContext& context) {
  (void)context;
  PassResult result;
  if (config_.alignment < 1 || !is_power_two(config_.alignment) ||
      config_.alignment > (1u << 20)) {
    add_error(result.diagnostics, "E_LAYOUT_ALIGN",
              "alignment must be a power of two in [1,2^20]");
    result.ok = false;
    return result;
  }
  if (config_.weight_alignment < 1 || !is_power_two(config_.weight_alignment) ||
      config_.weight_alignment > (1u << 20)) {
    add_error(result.diagnostics, "E_LAYOUT_ALIGN",
              "weight_alignment must be a power of two in [1,2^20]");
    result.ok = false;
    return result;
  }

  LayoutPlan plan = compute_layout_plan(graph, config_);
  IRGraph& g = graph.root;
  std::ostringstream plan_text;
  for (const LayoutEntry& e : plan.entries) {
    IRValue* v = g.find_value(e.value);
    if (!v) continue;
    v->attrs["layout"] = attr_string(e.layout);
    v->attrs["layout.code"] = attr_int(e.layout_code);
    v->attrs["layout.region"] = attr_string(e.region);
    v->attrs["layout.device"] = attr_string(e.device);
    v->attrs["layout.alignment"] = attr_int(e.alignment);
    v->attrs["layout.offset"] = attr_int(static_cast<int64_t>(e.offset));
    v->attrs["layout.size_bytes"] =
        attr_int(static_cast<int64_t>(e.size_bytes));
    v->attrs["layout.slot"] = attr_int(e.slot);
    v->attrs["layout.packed"] = attr_bool(e.packed);
    v->attrs["layout.constant"] = attr_bool(e.constant);
    v->attrs["layout.dynamic_size"] = attr_bool(e.dynamic_size);
    v->attrs["layout.bandwidth_class"] = attr_int(e.bandwidth_class);
    v->attrs["layout.prefetch_priority"] = attr_int(e.prefetch_priority);
    plan_text << "value=" << e.value << ":name=" << e.name
              << ":region=" << e.region << ":layout=" << e.layout
              << ":device=" << e.device << ":align=" << e.alignment
              << ":offset=" << e.offset << ":size=" << e.size_bytes
              << ":slot=" << e.slot << ":packed=" << (e.packed ? 1 : 0)
              << "\n";
  }
  g.metadata["layout.plan"] = plan_text.str();
  g.metadata["layout.weights_bytes"] = std::to_string(plan.weights_bytes);
  g.metadata["layout.activation_base"] = std::to_string(plan.activation_base);
  g.metadata["layout.activation_bytes"] =
      std::to_string(plan.activation_bytes);
  g.metadata["layout.peak_bytes"] = std::to_string(plan.peak_bytes);
  g.metadata["layout.slot_count"] = std::to_string(plan.slot_count);

  result.changed = !plan.entries.empty();
  result.metrics["weights_bytes"] =
      attr_int(static_cast<int64_t>(plan.weights_bytes));
  result.metrics["activation_bytes"] =
      attr_int(static_cast<int64_t>(plan.activation_bytes));
  result.metrics["peak_bytes"] =
      attr_int(static_cast<int64_t>(plan.peak_bytes));
  result.metrics["slot_count"] =
      attr_int(static_cast<int64_t>(plan.slot_count));
  result.summary = "layout assigned: weights=" +
                   std::to_string(plan.weights_bytes) + "B, activations=" +
                   std::to_string(plan.activation_bytes) + "B, " +
                   std::to_string(plan.slot_count) + " slot(s)";
  result.ok = !has_errors(result.diagnostics);
  return result;
}

// ===========================================================================
// Early-exit placement
// ===========================================================================
namespace {

double expected_depth_from_entries(int64_t total_layers,
                                   const std::vector<EarlyExitPlanEntry>& es) {
  if (total_layers <= 0) total_layers = 1;
  double survival = 1.0;
  double expected = 0.0;
  for (int64_t l = 1; l <= total_layers; ++l) {
    expected += survival;
    for (const auto& e : es) {
      if (e.depth == l) survival *= (1.0 - std::max(0.0, std::min(1.0,
                                                               e.exit_probability)));
    }
  }
  return expected;
}

}  // namespace

std::vector<EarlyExitPlanEntry> collect_early_exit_plan(const GraphV2& graph) {
  std::vector<EarlyExitPlanEntry> out;
  const IRGraph& g = graph.root;
  for (const IRNode& n : g.nodes) {
    if (!attr_get_bool(n.attrs, "early_exit.entry", false)) continue;
    EarlyExitPlanEntry e;
    e.index = static_cast<uint32_t>(
        std::max<int64_t>(0, attr_get_int(n.attrs, "exit.index", 0)));
    e.depth = attr_get_int(n.attrs, "exit.depth", 1);
    e.anchor_node = attr_get_string(n.attrs, "exit.anchor_name", "");
    e.anchor_node_id = static_cast<NodeId>(
        attr_get_int(n.attrs, "exit.anchor_id", -1));
    e.gate_node = static_cast<NodeId>(
        attr_get_int(n.attrs, "exit.gate_id", -1));
    e.threshold = attr_get_float(n.attrs, "exit.threshold", 0.5);
    e.exit_probability = attr_get_float(n.attrs, "exit.probability", 0.0);
    e.survival_probability = attr_get_float(n.attrs, "exit.survival", 1.0);
    out.push_back(e);
  }
  std::sort(out.begin(), out.end(),
            [](const EarlyExitPlanEntry& a, const EarlyExitPlanEntry& b) {
              if (a.index != b.index) return a.index < b.index;
              return a.depth < b.depth;
            });
  return out;
}

PassResult EarlyExitPlacementPass::run(GraphV2& graph, PassContext& context) {
  (void)context;
  PassResult result;
  IRGraph& g = graph.root;

  for (const ExitPointSpec& p : config_.points) {
    if (p.threshold < 0.0 || p.threshold > 1.0 ||
        p.exit_probability < 0.0 || p.exit_probability > 1.0) {
      add_error(result.diagnostics, "E_EXIT_CONFIG",
                "exit threshold and probability must be in [0,1]");
      result.ok = false;
      return result;
    }
  }

  std::vector<EarlyExitPlanEntry> entries;

  if (config_.points.empty()) {
    // Existing early_exit_gate nodes are authoritative.
    std::vector<NodeId> order;
    if (!g.toposort(order, nullptr)) {
      order.clear();
      for (const IRNode& n : g.nodes) order.push_back(n.id);
    }
    double survival = 1.0;
    uint32_t idx = 0;
    for (NodeId nid : order) {
      if (nid >= g.nodes.size()) continue;
      IRNode& n = g.nodes[nid];
      if (n.op != "early_exit_gate") {
        if (config_.annotate_downstream_probability && survival < 1.0)
          n.attrs["early_exit.exec_probability"] = attr_float(survival);
        continue;
      }
      if (n.inputs.size() < 1 || n.outputs.size() < 2) {
        add_error(result.diagnostics, "E_EXIT_GATE",
                  "early_exit_gate requires 1..2 inputs and 2 outputs", nid);
        continue;
      }
      double threshold = attr_get_float(n.attrs, "threshold",
                                        config_.default_threshold);
      if (!attr_has(n.attrs, "threshold"))
        n.attrs["threshold"] = attr_float(threshold);
      double prob = attr_get_float(n.attrs, "exit_probability", 0.0);
      if (!attr_has(n.attrs, "exit_probability"))
        n.attrs["exit_probability"] = attr_float(prob);
      EarlyExitPlanEntry e;
      e.index = idx;
      e.depth = static_cast<int64_t>(idx) + 1;
      e.anchor_node = n.name;
      e.anchor_node_id = nid;
      e.gate_node = nid;
      e.threshold = threshold;
      e.exit_probability = prob;
      e.survival_probability = survival;
      entries.push_back(e);
      n.attrs["early_exit.entry"] = attr_bool(true);
      n.attrs["early_exit.gate"] = attr_bool(true);
      n.attrs["exit.index"] = attr_int(e.index);
      n.attrs["exit.depth"] = attr_int(e.depth);
      n.attrs["exit.threshold"] = attr_float(e.threshold);
      n.attrs["exit.probability"] = attr_float(prob);
      n.attrs["exit.survival"] = attr_float(survival);
      n.attrs["exit.anchor_name"] = attr_string(n.name);
      n.attrs["exit.anchor_id"] = attr_int(nid);
      n.attrs["exit.gate_id"] = attr_int(nid);
      survival *= (1.0 - prob);
      ++idx;
    }
    int64_t total_layers = config_.total_layers;
    if (total_layers <= 0) {
      auto it = g.metadata.find("model.layers");
      if (it != g.metadata.end()) {
        try {
          total_layers = std::stoll(it->second);
        } catch (...) {
          total_layers = 0;
        }
      }
    }
    if (total_layers < static_cast<int64_t>(entries.size()))
      total_layers = static_cast<int64_t>(entries.size());
    if (total_layers <= 0) total_layers = 1;
    double expected = expected_depth_from_entries(total_layers, entries);
    std::ostringstream plan_text;
    for (const auto& e : entries) {
      plan_text << "index=" << e.index << ":depth=" << e.depth
                << ":anchor=" << e.anchor_node << ":gate=" << e.gate_node
                << ":threshold=" << fmt_num(e.threshold)
                << ":probability=" << fmt_num(e.exit_probability)
                << ":survival=" << fmt_num(e.survival_probability) << "\n";
    }
    graph.root.metadata["early_exit.plan"] = plan_text.str();
    graph.root.metadata["early_exit.enabled"] =
        entries.empty() ? "false" : "true";
    graph.root.metadata["early_exit.points"] =
        std::to_string(entries.size());
    graph.root.metadata["early_exit.total_layers"] =
        std::to_string(total_layers);
    graph.root.metadata["early_exit.expected_depth"] = fmt_num(expected);
    graph.root.metadata["early_exit.expected_layers"] = fmt_num(expected);
    graph.root.metadata["early_exit.inserted_gates"] = "0";

    result.changed = !entries.empty();
    result.metrics["points"] =
        attr_int(static_cast<int64_t>(entries.size()));
    result.metrics["inserted_gates"] = attr_int(0);
    result.metrics["expected_depth"] = attr_float(expected);
    result.summary = entries.empty()
                         ? "no early-exit gates found"
                         : "annotated " + std::to_string(entries.size()) +
                               " existing early-exit gate(s)";
    result.ok = !has_errors(result.diagnostics);
    return result;
  }

  // Resolve anchors and order by topological position.
  std::vector<NodeId> order;
  if (!g.toposort(order, nullptr)) {
    order.clear();
    for (const IRNode& n : g.nodes) order.push_back(n.id);
  }
  std::map<NodeId, size_t> pos;
  for (size_t i = 0; i < order.size(); ++i) pos[order[i]] = i;

  struct Resolved {
    size_t pos = 0;
    size_t config_index = 0;
    ExitPointSpec spec;
    NodeId anchor = kInvalidNode;
  };
  std::vector<Resolved> resolved;
  std::set<NodeId> used_anchors;
  for (size_t i = 0; i < config_.points.size(); ++i) {
    const ExitPointSpec& spec = config_.points[i];
    NodeId anchor = kInvalidNode;
    if (!spec.after_node.empty()) {
      for (const IRNode& n : g.nodes) {
        if (n.name == spec.after_node) {
          if (anchor != kInvalidNode) {
            add_error(result.diagnostics, "E_EXIT_ANCHOR",
                      "ambiguous early-exit anchor node name '" +
                          spec.after_node + "'");
            anchor = kInvalidNode;
            break;
          }
          anchor = n.id;
        }
      }
      if (anchor == kInvalidNode) {
        if (result.diagnostics.empty() ||
            result.diagnostics.back().code != "E_EXIT_ANCHOR") {
          add_error(result.diagnostics, "E_EXIT_ANCHOR",
                    "early-exit anchor node not found: '" + spec.after_node +
                        "'");
        }
        continue;
      }
    } else if (spec.after_node_id != kInvalidNode &&
               g.find_node(spec.after_node_id)) {
      anchor = spec.after_node_id;
    } else {
      add_error(result.diagnostics, "E_EXIT_ANCHOR",
                "early-exit point has no valid anchor node");
      continue;
    }
    if (used_anchors.count(anchor)) {
      add_error(result.diagnostics, "E_EXIT_ANCHOR",
                "duplicate early-exit anchor node", anchor);
      continue;
    }
    used_anchors.insert(anchor);
    Resolved r;
    r.pos = pos.count(anchor) ? pos[anchor] : order.size();
    r.config_index = i;
    r.spec = spec;
    r.anchor = anchor;
    resolved.push_back(r);
  }
  if (has_errors(result.diagnostics)) {
    result.ok = false;
    return result;
  }
  std::sort(resolved.begin(), resolved.end(),
            [](const Resolved& a, const Resolved& b) {
              if (a.pos != b.pos) return a.pos < b.pos;
              return a.config_index < b.config_index;
            });

  int64_t total_layers = config_.total_layers;
  if (total_layers <= 0) {
    auto it = g.metadata.find("model.layers");
    if (it != g.metadata.end()) {
      try {
        total_layers = std::stoll(it->second);
      } catch (...) {
        total_layers = 0;
      }
    }
  }
  if (total_layers < static_cast<int64_t>(resolved.size()))
    total_layers = static_cast<int64_t>(resolved.size());
  if (total_layers <= 0) total_layers = 1;

  std::set<NodeId> gate_nodes;
  std::map<NodeId, double> exit_prob_by_node;
  size_t inserted_count = 0;
  double survival = 1.0;
  for (size_t i = 0; i < resolved.size(); ++i) {
    const Resolved& r = resolved[i];
    EarlyExitPlanEntry e;
    e.index = static_cast<uint32_t>(i);
    e.depth = static_cast<int64_t>(i) + 1;
    e.anchor_node_id = r.anchor;
    e.anchor_node = r.spec.after_node;
    if (e.anchor_node.empty()) {
      const IRNode* an = g.find_node(r.anchor);
      if (an) e.anchor_node = an->name;
    }
    e.threshold = r.spec.threshold;
    e.exit_probability = r.spec.exit_probability;
    e.survival_probability = survival;

    NodeId anchor_id = r.anchor;
    IRNode* anchor = g.find_node(anchor_id);
    if (!anchor) continue;
    anchor->attrs["early_exit.point"] = attr_bool(true);
    anchor->attrs["exit.index"] = attr_int(e.index);
    anchor->attrs["exit.depth"] = attr_int(e.depth);
    anchor->attrs["exit.threshold"] = attr_float(e.threshold);
    anchor->attrs["exit.probability"] = attr_float(e.exit_probability);
    anchor->attrs["exit.survival"] = attr_float(survival);
    anchor->attrs["exit.anchor_name"] = attr_string(e.anchor_node);
    anchor->attrs["exit.anchor_id"] = attr_int(anchor_id);

    if (config_.insert_gates) {
      if (anchor->outputs.empty()) {
        add_error(result.diagnostics, "E_EXIT_ANCHOR",
                  "early-exit anchor has no outputs", anchor_id);
        continue;
      }
      ValueId anchor_out = anchor->outputs[0];
      const IRValue* av = g.find_value(anchor_out);
      if (!av) {
        add_error(result.diagnostics, "E_EXIT_ANCHOR",
                  "early-exit anchor output value missing", anchor_id);
        continue;
      }
      TensorType hidden_type = av->type;
      TensorType decision_type(DType::BOOL, hidden_type.shape,
                               hidden_type.device);
      std::string base = config_.gate_prefix + "." +
                         std::to_string(e.index);
      ValueId hidden = g.add_value(hidden_type, base + ".hidden");
      ValueId decision = g.add_value(decision_type, base + ".exit");
      g.replace_uses(anchor_out, hidden);
      AttrMap attrs;
      attrs["exit.depth"] = attr_int(e.depth);
      attrs["exit.threshold"] = attr_float(e.threshold);
      attrs["exit.index"] = attr_int(e.index);
      attrs["exit.probability"] = attr_float(e.exit_probability);
      attrs["exit.survival"] = attr_float(survival);
      attrs["exit.anchor_name"] = attr_string(e.anchor_node);
      attrs["exit.anchor_id"] = attr_int(anchor_id);
      attrs["exit.policy"] = attr_string("confidence_threshold");
      attrs["exit.input_index"] = attr_int(0);
      NodeId gate = g.add_node("early_exit_gate", {anchor_out},
                               {hidden, decision}, attrs, base, SourceLoc(),
                               kNodeSideEffect);
      IRNode* gn = g.find_node(gate);
      if (gn) {
        gn->attrs["early_exit.gate"] = attr_bool(true);
        gn->attrs["early_exit.entry"] = attr_bool(true);
        gn->attrs["exit.gate_id"] = attr_int(gate);
      }
      IRNode* an = g.find_node(anchor_id);
      if (an) an->attrs["exit.gate_id"] = attr_int(gate);
      e.gate_node = gate;
      gate_nodes.insert(gate);
      exit_prob_by_node[gate] = e.exit_probability;
      ++inserted_count;
    } else {
      exit_prob_by_node[anchor_id] = e.exit_probability;
      IRNode* an = g.find_node(anchor_id);
      if (an) {
        an->attrs["early_exit.entry"] = attr_bool(true);
        an->attrs["exit.gate_id"] = attr_int(-1);
      }
    }
    entries.push_back(e);
    survival *= (1.0 - e.exit_probability);
  }
  if (has_errors(result.diagnostics)) {
    result.ok = false;
    return result;
  }

  // Downstream execution probability annotation in topological order.
  if (config_.annotate_downstream_probability) {
    std::vector<NodeId> order2;
    if (!g.toposort(order2, nullptr)) {
      order2.clear();
      for (const IRNode& n : g.nodes) order2.push_back(n.id);
    }
    double surv = 1.0;
    for (NodeId nid : order2) {
      if (nid >= g.nodes.size()) continue;
      IRNode& n = g.nodes[nid];
      bool is_exit_marker = exit_prob_by_node.count(nid) > 0;
      if (!is_exit_marker && surv < 1.0) {
        n.attrs["early_exit.exec_probability"] = attr_float(surv);
      }
      if (is_exit_marker) {
        double p = exit_prob_by_node[nid];
        double prior_survival = surv;
        surv *= (1.0 - p);
        if (n.op == "early_exit_gate" && prior_survival < 1.0) {
          // gate itself executes with probability before its exit check
          n.attrs["early_exit.exec_probability"] =
              attr_float(prior_survival);
        }
      }
    }
  }

  double expected = expected_depth_from_entries(total_layers, entries);
  std::ostringstream plan_text;
  for (const auto& e : entries) {
    plan_text << "index=" << e.index << ":depth=" << e.depth
              << ":anchor=" << e.anchor_node
              << ":anchor_id=" << e.anchor_node_id
              << ":gate=" << e.gate_node
              << ":threshold=" << fmt_num(e.threshold)
              << ":probability=" << fmt_num(e.exit_probability)
              << ":survival=" << fmt_num(e.survival_probability) << "\n";
  }
  graph.root.metadata["early_exit.plan"] = plan_text.str();
  graph.root.metadata["early_exit.enabled"] =
      entries.empty() ? "false" : "true";
  graph.root.metadata["early_exit.points"] =
      std::to_string(entries.size());
  graph.root.metadata["early_exit.total_layers"] =
      std::to_string(total_layers);
  graph.root.metadata["early_exit.expected_depth"] = fmt_num(expected);
  graph.root.metadata["early_exit.expected_layers"] = fmt_num(expected);
  graph.root.metadata["early_exit.inserted_gates"] =
      std::to_string(gate_nodes.size());

  result.changed = !entries.empty();
  result.metrics["points"] =
      attr_int(static_cast<int64_t>(entries.size()));
  result.metrics["inserted_gates"] =
      attr_int(static_cast<int64_t>(inserted_count));
  result.metrics["expected_depth"] = attr_float(expected);
  result.summary = "placed " + std::to_string(entries.size()) +
                   " early-exit point(s), inserted " +
                   std::to_string(gate_nodes.size()) + " gate(s)";
  result.ok = !has_errors(result.diagnostics);
  return result;
}

// ===========================================================================
// Plan collectors and standard pipeline
// ===========================================================================
std::vector<FusionRecord> collect_fusion_plan(const GraphV2& graph) {
  std::vector<FusionRecord> out;
  for (const IRNode& n : graph.root.nodes) {
    if (!attr_has(n.attrs, "fusion.pattern")) continue;
    FusionRecord r;
    r.kernel_id = static_cast<uint32_t>(
        std::max<int64_t>(0, attr_get_int(n.attrs, "fusion.kernel_id", 0)));
    r.pattern = attr_get_string(n.attrs, "fusion.pattern", "");
    r.kernel_name = attr_get_string(n.attrs, "fusion.kernel", "");
    r.node = n.id;
    r.node_name = n.name;
    r.op = n.op;
    r.absorbed_ops = attr_get_int(n.attrs, "fusion.absorbed", 0);
    out.push_back(r);
  }
  std::sort(out.begin(), out.end(),
            [](const FusionRecord& a, const FusionRecord& b) {
              if (a.kernel_id != b.kernel_id)
                return a.kernel_id < b.kernel_id;
              return a.node < b.node;
            });
  return out;
}

PassManager make_standard_pass_manager(const StandardPassOptions& options) {
  PassManager pm;
  pm.set_context(options.context);
  pm.add_pass(std::make_shared<MoERoutingPass>(options.moe));
  pm.add_pass(std::make_shared<SparsityPass>(options.sparsity));
  pm.add_pass(std::make_shared<KernelFusionPass>(options.fusion));
  pm.add_pass(std::make_shared<EarlyExitPlacementPass>(options.early_exit));
  pm.add_pass(std::make_shared<QuantizationPlanPass>(options.quant));
  pm.add_pass(std::make_shared<LayoutPass>(options.layout));
  return pm;
}

}  // namespace v2
}  // namespace ir
}  // namespace qwan
