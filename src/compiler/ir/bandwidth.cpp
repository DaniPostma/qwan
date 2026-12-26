#include "bandwidth.hpp"

#include <algorithm>
#include <cmath>
#include <map>
#include <set>
#include <sstream>

namespace qwan {
namespace ir {
namespace v2 {

namespace {

double attr_num(const AttrMap& attrs, const std::string& key, double def) {
  auto it = attrs.find(key);
  if (it == attrs.end()) return def;
  if (auto p = std::get_if<double>(&it->second)) return *p;
  if (auto p = std::get_if<int64_t>(&it->second)) return static_cast<double>(*p);
  return def;
}

bool attr_flag(const AttrMap& attrs, const std::string& key) {
  auto it = attrs.find(key);
  if (it == attrs.end()) return false;
  if (auto p = std::get_if<bool>(&it->second)) return *p;
  if (auto p = std::get_if<int64_t>(&it->second)) return *p != 0;
  return false;
}

double clamped_factor(const AttrMap& attrs, const std::string& key,
                      double def) {
  if (!attr_has(attrs, key)) return def;
  double v = attr_num(attrs, key, def);
  if (!(v >= 0.0)) return def;  // NaN also falls back
  return std::min(1.0, v);
}

bool attr_text(const AttrMap& attrs, const std::string& key, std::string& out) {
  auto it = attrs.find(key);
  if (it == attrs.end()) return false;
  if (auto p = std::get_if<std::string>(&it->second)) {
    out = *p;
    return true;
  }
  if (auto p = std::get_if<int64_t>(&it->second)) {
    out = std::to_string(*p);
    return true;
  }
  return false;
}

double dtype_bits(DType dt) {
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

std::string scheme_name_from_code(int64_t code) {
  if (code >= 0 && code <= 8) {
    return quant_scheme_name(static_cast<QuantScheme>(code));
  }
  return "unknown";
}

int64_t scheme_code_from_string(const std::string& s) {
  if (s == "none") return 0;
  if (s == "per_tensor_affine" || s == "per_tensor") return 1;
  if (s == "per_channel_affine" || s == "per_channel") return 2;
  if (s == "per_group_affine" || s == "per_group") return 3;
  if (s == "per_expert_affine" || s == "per_expert") return 4;
  if (s == "block_fp") return 5;
  if (s == "per_group_symmetric") return 6;
  if (s == "per_channel_symmetric") return 7;
  if (s == "per_tensor_symmetric") return 8;
  return -1;
}

bool value_is_weight(const IRGraph& g, ValueId id, const IRValue*& out) {
  const IRValue* v = g.find_value(id);
  if (!v) return false;
  bool is_w = v->is_constant;
  if (!is_w && attr_flag(v->attrs, "is_parameter")) is_w = true;
  if (!is_w && attr_flag(v->attrs, "moe.expert_weight")) is_w = true;
  if (!is_w) {
    std::string role;
    if (attr_text(v->attrs, "role", role) && role == "weight") is_w = true;
  }
  if (!is_w && v->producer != kInvalidNode) {
    const IRNode* p = g.find_node(v->producer);
    if (p) {
      if (p->op == "constant") is_w = true;
      if (p->op == "input" &&
          (attr_flag(p->attrs, "is_parameter") ||
           attr_flag(p->attrs, "is_param") ||
           attr_flag(p->attrs, "parameter"))) {
        is_w = true;
      }
    }
  }
  if (is_w) out = v;
  return is_w;
}

bool node_is_compute_heavy(const std::string& op) {
  return op == "matmul" || op == "linear" ||
         op == "fused_linear_activation" || op == "embedding" ||
         op == "moe_expert_gemm" || op == "moe_layer" ||
         op == "sparse_matmul" || op == "sparse_linear";
}

}  // namespace

QuantBitsInfo parse_quant_attrs(const AttrMap& attrs, const TensorType& type) {
  QuantBitsInfo info;
  auto it = attrs.find("quant.scheme");
  if (it != attrs.end()) {
    if (auto p = std::get_if<std::string>(&it->second)) {
      info.scheme = *p;
    } else if (auto p = std::get_if<int64_t>(&it->second)) {
      info.scheme = scheme_name_from_code(*p);
    }
  }
  double eff = attr_num(attrs, "quant.effective_bits", 0.0);
  if (eff > 0.0) {
    info.effective_bits = eff;
    if (info.scheme.empty()) info.scheme = "custom";
    return info;
  }
  double bits = attr_num(attrs, "quant.bits", 0.0);
  if (bits <= 0.0) {
    if (!info.scheme.empty() && info.scheme != "none") {
      int64_t code = scheme_code_from_string(info.scheme);
      if (code == 1 || code == 2 || code == 3 || code == 4 || code == 5 ||
          code == 6 || code == 7 || code == 8) {
        info.effective_bits = dtype_bits(type.dtype);
        return info;
      }
    }
    info.effective_bits = 0.0;
    return info;
  }
  if (info.scheme.empty()) {
    info.scheme = "per_group_symmetric";
  }
  int64_t code = scheme_code_from_string(info.scheme);
  double group = attr_num(attrs, "quant.group_size", 0.0);
  double overhead = 0.0;
  bool affine = (code == 1 || code == 2 || code == 3 || code == 4);
  bool group_scheme = (code == 3 || code == 5 || code == 6);
  if (affine) {
    // f32 scale + zero point metadata. For per-group this is amortized over the
    // group; per-channel/tensor amortize over the channel/whole row.
    if (code == 3 && group > 0.0) {
      overhead = 40.0 / group;
    } else if (code == 2 || code == 4) {
      double d = 0.0;
      if (!type.shape.empty() && type.shape.back() > 0)
        d = static_cast<double>(type.shape.back());
      overhead = d > 0.0 ? 40.0 / d : 0.0;
    } else if (code == 1) {
      double n = static_cast<double>(type.numel());
      overhead = n > 0.0 ? 40.0 / n : 0.0;
    }
  } else if (group_scheme) {
    if (group > 0.0) overhead = (code == 5 ? 8.0 : 32.0) / group;
  } else if (code == 7) {
    double d = (!type.shape.empty() && type.shape.back() > 0)
                   ? static_cast<double>(type.shape.back())
                   : 0.0;
    overhead = d > 0.0 ? 32.0 / d : 0.0;
  } else if (code == 8) {
    double n = static_cast<double>(type.numel());
    overhead = n > 0.0 ? 32.0 / n : 0.0;
  }
  info.effective_bits = bits + overhead;
  return info;
}

BandwidthAnalysis analyze_bandwidth(const GraphV2& graph,
                                    const BandwidthConfig& config) {
  BandwidthAnalysis a;
  const IRGraph& g = graph.root;
  std::vector<NodeId> order;
  if (!g.toposort(order, nullptr)) {
    order.clear();
    for (const IRNode& n : g.nodes) order.push_back(n.id);
  }

  std::set<ValueId> counted_weights;
  std::set<ValueId> counted_act;
  int64_t attention_nodes = 0;

  for (NodeId nid : order) {
    if (nid >= g.nodes.size()) continue;
    const IRNode& node = g.nodes[nid];
    NodeBandwidth nb;
    nb.node = node.id;
    nb.op = node.op;

    // Per-node structural factors.
    double moe_frac = attr_num(node.attrs, "moe.active_fraction", -1.0);
    double sparse_density = attr_num(node.attrs, "sparse.density", -1.0);
    double sparse_storage = attr_num(node.attrs, "sparse.storage_ratio", -1.0);
    double exit_prob = attr_num(node.attrs, "early_exit.exec_probability", -1.0);
    nb.moe = node.op == "moe_layer" || node.op == "moe_expert_gemm" ||
             node.op == "moe_combine" || node.op == "moe_router" ||
             moe_frac >= 0.0;
    nb.sparse = node.op == "sparse_matmul" || node.op == "sparse_linear" ||
                sparse_density >= 0.0 || sparse_storage >= 0.0;
    nb.early_exit = node.op == "early_exit_gate" ||
                    node.op == "early_exit_return" || exit_prob >= 0.0;

    // Weight operands. Each unique weight storage is charged to its first
    // consumer in deterministic topological order.
    double unique_bits_weighted = 0.0;
    double unique_params = 0.0;
    for (ValueId vid : node.inputs) {
      const IRValue* v = nullptr;
      if (!value_is_weight(g, vid, v)) continue;
      if (counted_weights.count(vid)) continue;
      counted_weights.insert(vid);

      double params = static_cast<double>(v->type.numel());
      if (params < 0.0) params = 0.0;
      QuantBitsInfo qi = parse_quant_attrs(v->attrs, v->type);
      double bits = qi.effective_bits > 0.0 ? qi.effective_bits
                                            : dtype_bits(v->type.dtype);
      if (nb.quant_scheme.empty() && !qi.scheme.empty())
        nb.quant_scheme = qi.scheme;

      // Value-level factors (set by passes) combine with node-level factors.
      // A present zero factor means the tensor is never touched (e.g. an
      // early-exit point with probability 1); it must not be clamped to 1.
      double v_moe = clamped_factor(v->attrs, "moe.active_fraction", 1.0);
      double v_sparse_density = clamped_factor(v->attrs, "sparse.density", 1.0);
      double v_sparse_storage =
          clamped_factor(v->attrs, "sparse.storage_ratio", 1.0);
      double v_exit =
          clamped_factor(v->attrs, "early_exit.exec_probability", 1.0);

      double node_moe = moe_frac >= 0.0 ? std::min(1.0, moe_frac) : 1.0;
      double node_density =
          sparse_density >= 0.0 ? std::min(1.0, sparse_density) : 1.0;
      double node_storage =
          sparse_storage >= 0.0 ? std::min(1.0, sparse_storage) : 1.0;
      double node_exit = exit_prob >= 0.0 ? std::min(1.0, exit_prob) : 1.0;

      double active_frac = v_moe * node_moe * v_sparse_density *
                           node_density * v_exit * node_exit;
      double storage_frac = v_moe * node_moe * v_sparse_storage *
                            node_storage * v_exit * node_exit;

      double dense_bytes = params * bits / 8.0;
      double eff_bytes = dense_bytes * storage_frac;

      nb.params += params;
      nb.active_params += params * active_frac;
      nb.dense_weight_bytes += dense_bytes;
      nb.weight_bytes += eff_bytes;
      nb.active_fraction = std::min(nb.active_fraction, active_frac);
      unique_bits_weighted += bits * params;
      unique_params += params;
    }
    if (unique_params > 0.0) {
      nb.effective_bits = unique_bits_weighted / unique_params;
    }

    // Activation traffic: outputs that are not weights. Constant/parameter
    // outputs are weight storage and are charged when consumed instead.
    for (ValueId vid : node.outputs) {
      if (counted_act.count(vid)) continue;
      const IRValue* v = g.find_value(vid);
      if (!v) continue;
      const IRValue* weight_probe = nullptr;
      if (value_is_weight(g, vid, weight_probe)) continue;
      counted_act.insert(vid);
      double bytes = static_cast<double>(v->type.byte_size());
      if (bytes > 0.0) nb.activation_bytes += 2.0 * bytes;  // write + read
    }

    if (node_is_compute_heavy(node.op)) {
      nb.flops = 2.0 * nb.active_params;
    }
    if (node.op == "attention" || node.op == "scaled_dot_product_attention" ||
        node.op == "fused_attention") {
      ++attention_nodes;
    }

    a.total_params += nb.params;
    a.active_params += nb.active_params;
    a.dense_weight_bytes += nb.dense_weight_bytes;
    a.weight_bytes += nb.weight_bytes;
    a.activation_bytes += nb.activation_bytes;
    a.per_node.push_back(nb);
  }

  // Graph-level activation workspace: config override or graph estimate.
  if (config.activation_workspace_bytes > 0.0) {
    a.activation_bytes = config.activation_workspace_bytes;
  } else if (a.activation_bytes <= 0.0) {
    a.activation_bytes = config.activation_fallback_bytes;
  }

  // Infer layer count for KV traffic.
  int64_t layers = config.layers;
  if (layers <= 0) {
    auto meta_int = [&](const std::string& key) -> int64_t {
      auto it = g.metadata.find(key);
      if (it == g.metadata.end()) return 0;
      try {
        return std::stoll(it->second);
      } catch (...) {
        return 0;
      }
    };
    layers = meta_int("model.layers");
    if (layers <= 0) layers = meta_int("early_exit.total_layers");
    if (layers <= 0 && attention_nodes > 0) layers = attention_nodes;
    if (layers <= 0) layers = 1;
  }
  a.inferred_layers = layers;

  double kv_bytes = 0.0;
  if (config.num_kv_heads > 0 && config.head_dim > 0 && config.context > 0 &&
      config.batch > 0) {
    kv_bytes = static_cast<double>(config.batch) *
               static_cast<double>(config.context) *
               static_cast<double>(layers) * 2.0 *
               static_cast<double>(config.num_kv_heads) *
               static_cast<double>(config.head_dim) * (config.kv_bits / 8.0);
  }
  a.kv_bytes = kv_bytes;

  double tokens_per_step =
      static_cast<double>(std::max<int64_t>(1, config.batch)) *
      std::max(1.0, config.spec_tokens_per_verify);
  a.tokens_per_step = tokens_per_step;
  a.step_bytes = a.weight_bytes + a.activation_bytes + a.kv_bytes;
  if (a.step_bytes <= 0.0) a.step_bytes = 1.0;
  a.bytes_per_token = a.step_bytes / tokens_per_step;
  a.effective_gbs = config.wall_gbs * config.efficiency;
  a.tokens_per_second =
      (a.effective_gbs * 1e9 / a.step_bytes) * tokens_per_step;

  double attn_flops_per_token = 0.0;
  if (config.include_attention_flops && config.use_attention_estimate &&
      attention_nodes > 0 && config.num_kv_heads > 0 &&
      config.head_dim > 0 && config.context > 0) {
    int64_t heads = config.num_heads > 0 ? config.num_heads : config.num_kv_heads;
    attn_flops_per_token = static_cast<double>(attention_nodes) * 4.0 *
                           static_cast<double>(config.context) *
                           static_cast<double>(heads) *
                           static_cast<double>(config.head_dim);
    double per_node_attn =
        attn_flops_per_token / static_cast<double>(attention_nodes);
    for (auto& nb : a.per_node) {
      if (nb.op == "attention" || nb.op == "scaled_dot_product_attention" ||
          nb.op == "fused_attention") {
        nb.flops += per_node_attn;
      }
    }
  }
  double total_flops_per_token = 2.0 * a.active_params + attn_flops_per_token;
  a.required_gflops = total_flops_per_token * a.tokens_per_second / 1e9;
  a.compute_headroom_ratio =
      a.required_gflops > 0.0
          ? config.compute_capability_gflops / a.required_gflops
          : 1.0;
  a.compute_feasible =
      a.required_gflops <= config.compute_capability_gflops;
  a.budget_feasible = a.tokens_per_second >= config.target_tokens_per_second;
  a.savings_bytes = a.dense_weight_bytes - a.weight_bytes;
  if (a.weight_bytes > 0.0) {
    a.effective_weight_bits =
        a.weight_bytes * 8.0 / std::max(1.0, a.active_params);
  }
  a.working_set_bytes = a.dense_weight_bytes + a.kv_bytes + a.activation_bytes;
  if (config.memory_cap_bytes > 0.0) {
    a.memory_feasible =
        a.working_set_bytes <=
        config.memory_cap_bytes * config.memory_safety_factor;
  }

  if (a.active_params <= 0.0) {
    Diagnostic d;
    d.severity = Diagnostic::Severity::Warning;
    d.code = "W_BANDWIDTH_NO_WEIGHTS";
    d.message =
        "bandwidth analysis found no parameter/weight operands; annotate "
        "weights as constants or parameters";
    a.diagnostics.push_back(d);
  }
  if (a.kv_bytes <= 0.0) {
    Diagnostic d;
    d.severity = Diagnostic::Severity::Info;
    d.code = "I_BANDWIDTH_NO_KV";
    d.message =
        "KV traffic not modeled (num_kv_heads/head_dim/context not provided)";
    a.diagnostics.push_back(d);
  }
  return a;
}

void apply_bandwidth_metadata(GraphV2& graph,
                              const BandwidthAnalysis& analysis) {
  IRGraph& g = graph.root;
  auto put = [&](const std::string& k, const std::string& v) {
    g.metadata[k] = v;
  };
  auto fmt = [](double v) {
    std::ostringstream ss;
    ss.precision(9);
    ss << v;
    return ss.str();
  };
  put("bandwidth.summary", bandwidth_summary(analysis));
  put("bandwidth.total_params", fmt(analysis.total_params));
  put("bandwidth.active_params", fmt(analysis.active_params));
  put("bandwidth.dense_weight_bytes", fmt(analysis.dense_weight_bytes));
  put("bandwidth.weight_bytes", fmt(analysis.weight_bytes));
  put("bandwidth.activation_bytes", fmt(analysis.activation_bytes));
  put("bandwidth.kv_bytes", fmt(analysis.kv_bytes));
  put("bandwidth.step_bytes", fmt(analysis.step_bytes));
  put("bandwidth.tokens_per_step", fmt(analysis.tokens_per_step));
  put("bandwidth.bytes_per_token", fmt(analysis.bytes_per_token));
  put("bandwidth.tokens_per_second", fmt(analysis.tokens_per_second));
  put("bandwidth.required_gflops", fmt(analysis.required_gflops));
  put("bandwidth.effective_gbs", fmt(analysis.effective_gbs));
  put("bandwidth.out_of_budget",
      analysis.budget_feasible ? "false" : "true");
  put("bandwidth.compute_feasible",
      analysis.compute_feasible ? "true" : "false");
  put("bandwidth.memory_feasible",
      analysis.memory_feasible ? "true" : "false");
  put("bandwidth.savings_bytes", fmt(analysis.savings_bytes));
  put("bandwidth.inferred_layers", std::to_string(analysis.inferred_layers));

  for (const NodeBandwidth& nb : analysis.per_node) {
    IRNode* node = g.find_node(nb.node);
    if (!node) continue;
    node->attrs["bandwidth.weight_bytes"] = attr_float(nb.weight_bytes);
    node->attrs["bandwidth.active_params"] = attr_float(nb.active_params);
    node->attrs["bandwidth.dense_weight_bytes"] =
        attr_float(nb.dense_weight_bytes);
    node->attrs["bandwidth.activation_bytes"] = attr_float(nb.activation_bytes);
    node->attrs["bandwidth.flops"] = attr_float(nb.flops);
    node->attrs["bandwidth.active_fraction"] =
        attr_float(nb.active_fraction);
    if (nb.effective_bits > 0.0)
      node->attrs["bandwidth.effective_bits"] = attr_float(nb.effective_bits);
    if (nb.moe) node->attrs["bandwidth.moe"] = attr_bool(true);
    if (nb.sparse) node->attrs["bandwidth.sparse"] = attr_bool(true);
    if (nb.early_exit) node->attrs["bandwidth.early_exit"] = attr_bool(true);
  }
}

std::string bandwidth_summary(const BandwidthAnalysis& a) {
  std::ostringstream ss;
  ss.precision(6);
  ss << "active_params=" << a.active_params << " total_params="
     << a.total_params << " weight_bytes=" << a.weight_bytes
     << " kv_bytes=" << a.kv_bytes
     << " activation_bytes=" << a.activation_bytes
     << " step_bytes=" << a.step_bytes << " bytes_per_token="
     << a.bytes_per_token << " tok_s=" << a.tokens_per_second
     << " required_gflops=" << a.required_gflops
     << " compute_feasible=" << (a.compute_feasible ? "true" : "false")
     << " budget_feasible=" << (a.budget_feasible ? "true" : "false")
     << " memory_feasible=" << (a.memory_feasible ? "true" : "false");
  return ss.str();
}

}  // namespace v2
}  // namespace ir
}  // namespace qwan
