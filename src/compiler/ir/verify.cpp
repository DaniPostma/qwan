#include "verify.hpp"

#include <algorithm>
#include <map>
#include <set>
#include <sstream>

#include "lowering.hpp"

namespace qwan {
namespace ir {

size_t VerifyResult::error_count() const {
  size_t n = 0;
  for (const auto& d : diagnostics) {
    if (d.is_error()) ++n;
  }
  return n;
}

std::string VerifyResult::report() const {
  std::ostringstream ss;
  ss << "verify: " << error_count() << " error(s), " << diagnostics.size()
     << " diagnostic(s)\n";
  ss << format_diagnostics(diagnostics);
  return ss.str();
}

namespace {

Diagnostic mk(Diagnostic::Severity sev, const std::string& code,
              const std::string& msg, const IRNode* node = nullptr,
              ValueId value = kInvalidValue) {
  Diagnostic d;
  d.severity = sev;
  d.code = code;
  d.message = msg;
  d.value = value;
  if (node) {
    d.node = node->id;
    d.loc = node->loc;
  }
  return d;
}

bool normalize_axis_ok(int64_t axis, int64_t rank, int64_t& out) {
  if (axis < 0) axis += rank;
  if (axis < 0 || axis >= rank) return false;
  out = axis;
  return true;
}

bool check_attr_kind(const AttrMap& attrs, const std::string& key,
                     const std::string& expected, bool required,
                     const IRNode& node, std::vector<Diagnostic>& diags) {
  auto it = attrs.find(key);
  if (it == attrs.end()) {
    if (required) {
      diags.push_back(mk(Diagnostic::Severity::Error, "E_ATTR_MISSING",
                         "op '" + node.op + "' requires attribute '" + key +
                             "'",
                         &node));
      return false;
    }
    return true;
  }
  std::string kind = attr_kind_name(it->second);
  // Allow int where float is requested.
  if (expected == "float" && kind == "int") return true;
  if (kind != expected) {
    diags.push_back(mk(Diagnostic::Severity::Error, "E_ATTR_TYPE",
                       "attribute '" + key + "' of '" + node.op +
                           "' must be " + expected + ", got " + kind,
                       &node));
    return false;
  }
  return true;
}

void validate_node_attrs(const IRGraph& g, const IRNode& node,
                         std::vector<Diagnostic>& diags) {
  const IRNode* np = &node;
  auto input_rank = [&](size_t i) -> int64_t {
    if (i >= node.inputs.size()) return -1;
    const IRValue* v = g.find_value(node.inputs[i]);
    if (!v) return -1;
    return static_cast<int64_t>(v->type.shape.size());
  };

  if (node.op == "reshape") {
    bool has_shape = attr_has(node.attrs, "shape");
    bool has_dims = attr_has(node.attrs, "dims");
    if (!has_shape && !has_dims) {
      diags.push_back(mk(Diagnostic::Severity::Error, "E_ATTR_MISSING",
                         "reshape requires shape or dims attribute", np));
    } else {
      std::string key = has_shape ? "shape" : "dims";
      if (check_attr_kind(node.attrs, key, "ints", true, node, diags)) {
        auto dims = attr_get_ints(node.attrs, key);
        int neg = 0;
        for (int64_t d : dims) {
          if (d == -1) ++neg;
          else if (d < -1) {
            diags.push_back(mk(Diagnostic::Severity::Error, "E_ATTR",
                               "reshape dimension must be >= -1", np));
            break;
          }
        }
        if (neg > 1) {
          diags.push_back(mk(Diagnostic::Severity::Error, "E_ATTR",
                             "reshape allows at most one -1 dimension", np));
        }
      }
    }
  } else if (node.op == "transpose" || node.op == "permute") {
    if (attr_has(node.attrs, "perm")) {
      if (check_attr_kind(node.attrs, "perm", "ints", false, node, diags)) {
        auto perm = attr_get_ints(node.attrs, "perm");
        int64_t rank = input_rank(0);
        if (rank >= 0 && static_cast<int64_t>(perm.size()) != rank) {
          diags.push_back(mk(Diagnostic::Severity::Error, "E_ATTR",
                             node.op + " perm length does not match rank", np));
        }
        std::set<int64_t> seen;
        for (int64_t p : perm) {
          int64_t nav = p;
          if (rank >= 0) {
            if (!normalize_axis_ok(p, rank, nav)) {
              diags.push_back(mk(Diagnostic::Severity::Error, "E_ATTR",
                                 node.op + " perm entry out of range", np));
              continue;
            }
          } else if (p < 0) {
            diags.push_back(mk(Diagnostic::Severity::Error, "E_ATTR",
                               node.op + " perm entry out of range", np));
            continue;
          }
          if (seen.count(nav)) {
            diags.push_back(mk(Diagnostic::Severity::Error, "E_ATTR",
                               node.op + " perm has duplicate entries", np));
          }
          seen.insert(nav);
        }
      }
    }
  } else if (node.op == "cast") {
    bool has_dtype = attr_has(node.attrs, "dtype");
    bool has_to = attr_has(node.attrs, "to");
    if (!has_dtype && !has_to) {
      diags.push_back(mk(Diagnostic::Severity::Error, "E_ATTR_MISSING",
                         "cast requires dtype or to attribute", np));
    } else {
      std::string key = has_dtype ? "dtype" : "to";
      if (check_attr_kind(node.attrs, key, "string", true, node, diags)) {
        if (dtype_from_string(attr_get_string(node.attrs, key)) ==
            DType::UNKNOWN) {
          diags.push_back(mk(Diagnostic::Severity::Error, "E_ATTR",
                             "cast target dtype is unknown", np));
        }
      }
    }
  } else if (node.op == "concat" || node.op == "gather" ||
             node.op == "softmax") {
    int64_t def_axis = (node.op == "concat" || node.op == "gather") ? 0 : -1;
    int64_t axis = def_axis;
    bool ok = true;
    if (node.op == "softmax") {
      if (attr_has(node.attrs, "axis")) {
        if (check_attr_kind(node.attrs, "axis", "int", false, node, diags))
          axis = attr_get_int(node.attrs, "axis");
        else
          ok = false;
      }
    } else if (attr_has(node.attrs, "axis")) {
      if (check_attr_kind(node.attrs, "axis", "int", false, node, diags))
        axis = attr_get_int(node.attrs, "axis");
      else
        ok = false;
    }
    int64_t rank = input_rank(0);
    if (ok && rank > 0) {
      int64_t na = 0;
      if (!normalize_axis_ok(axis, rank, na)) {
        diags.push_back(mk(Diagnostic::Severity::Error, "E_ATTR",
                           node.op + " axis out of range", np));
      }
    }
  } else if (node.op == "split") {
    if (attr_has(node.attrs, "axis")) {
      check_attr_kind(node.attrs, "axis", "int", false, node, diags);
    }
    int64_t rank = input_rank(0);
    if (rank > 0) {
      int64_t axis = attr_get_int(node.attrs, "axis", -1);
      int64_t na = 0;
      if (!normalize_axis_ok(axis, rank, na)) {
        diags.push_back(mk(Diagnostic::Severity::Error, "E_ATTR",
                           "split axis out of range", np));
      }
    }
    if (attr_has(node.attrs, "sizes")) {
      if (check_attr_kind(node.attrs, "sizes", "ints", false, node, diags)) {
        for (int64_t s : attr_get_ints(node.attrs, "sizes")) {
          if (s < -1) {
            diags.push_back(mk(Diagnostic::Severity::Error, "E_ATTR",
                               "split size must be >= -1", np));
            break;
          }
        }
      }
    }
    if (attr_has(node.attrs, "split")) {
      check_attr_kind(node.attrs, "split", "ints", false, node, diags);
    }
    if (attr_has(node.attrs, "num_outputs")) {
      if (check_attr_kind(node.attrs, "num_outputs", "int", false, node,
                          diags)) {
        if (attr_get_int(node.attrs, "num_outputs") <= 0) {
          diags.push_back(mk(Diagnostic::Severity::Error, "E_ATTR",
                             "split num_outputs must be positive", np));
        }
      }
    }
  } else if (node.op == "linear" || node.op == "fused_linear_activation") {
    if (attr_has(node.attrs, "weight_layout")) {
      check_attr_kind(node.attrs, "weight_layout", "string", false, node,
                      diags);
    }
    std::string layout = attr_get_string(node.attrs, "weight_layout", "out_in");
    if (layout != "out_in" && layout != "in_out") {
      diags.push_back(mk(Diagnostic::Severity::Error, "E_ATTR",
                         "weight_layout must be out_in or in_out", np));
    }
    if (attr_has(node.attrs, "transposed"))
      check_attr_kind(node.attrs, "transposed", "bool", false, node, diags);
    if (node.op == "fused_linear_activation") {
      if (!attr_has(node.attrs, "activation")) {
        diags.push_back(mk(Diagnostic::Severity::Error, "E_ATTR_MISSING",
                           "fused_linear_activation requires activation",
                           np));
      } else if (check_attr_kind(node.attrs, "activation", "string", true,
                                 node, diags)) {
        std::string act = attr_get_string(node.attrs, "activation");
        if (act != "relu" && act != "gelu" && act != "silu") {
          diags.push_back(mk(Diagnostic::Severity::Error, "E_ATTR",
                             "activation must be relu, gelu, or silu", np));
        }
      }
    }
  } else if (node.op == "reduce_sum" || node.op == "reduce_mean" ||
             node.op == "reduce_max") {
    int64_t rank = input_rank(0);
    if (attr_has(node.attrs, "axes")) {
      if (check_attr_kind(node.attrs, "axes", "ints", false, node, diags)) {
        for (int64_t a : attr_get_ints(node.attrs, "axes")) {
          int64_t na = 0;
          if (rank > 0 && !normalize_axis_ok(a, rank, na)) {
            diags.push_back(mk(Diagnostic::Severity::Error, "E_ATTR",
                               node.op + " axis out of range", np));
            break;
          }
        }
      }
    }
    if (attr_has(node.attrs, "keepdims"))
      check_attr_kind(node.attrs, "keepdims", "bool", false, node, diags);
  } else if (node.op == "argmax") {
    if (attr_has(node.attrs, "axis"))
      check_attr_kind(node.attrs, "axis", "int", false, node, diags);
    int64_t rank = input_rank(0);
    if (rank > 0) {
      int64_t na = 0;
      if (!normalize_axis_ok(attr_get_int(node.attrs, "axis", -1), rank, na)) {
        diags.push_back(mk(Diagnostic::Severity::Error, "E_ATTR",
                           "argmax axis out of range", np));
      }
    }
    if (attr_has(node.attrs, "keepdims"))
      check_attr_kind(node.attrs, "keepdims", "bool", false, node, diags);
  } else if (node.op == "slice") {
    bool ok = check_attr_kind(node.attrs, "axes", "ints", true, node, diags);
    ok = check_attr_kind(node.attrs, "starts", "ints", true, node, diags) &&
         ok;
    ok = check_attr_kind(node.attrs, "ends", "ints", true, node, diags) && ok;
    if (ok) {
      auto axes = attr_get_ints(node.attrs, "axes");
      auto starts = attr_get_ints(node.attrs, "starts");
      auto ends = attr_get_ints(node.attrs, "ends");
      if (axes.size() != starts.size() || axes.size() != ends.size()) {
        diags.push_back(mk(Diagnostic::Severity::Error, "E_ATTR",
                           "slice axes/starts/ends lengths differ", np));
      }
      int64_t rank = input_rank(0);
      if (rank > 0) {
        for (int64_t a : axes) {
          int64_t na = 0;
          if (!normalize_axis_ok(a, rank, na)) {
            diags.push_back(mk(Diagnostic::Severity::Error, "E_ATTR",
                               "slice axis out of range", np));
            break;
          }
        }
      }
    }
  } else if (node.op == "pad") {
    if (check_attr_kind(node.attrs, "pads", "ints", true, node, diags)) {
      auto pads = attr_get_ints(node.attrs, "pads");
      int64_t rank = input_rank(0);
      if (rank >= 0 &&
          static_cast<int64_t>(pads.size()) != 2 * rank) {
        diags.push_back(mk(Diagnostic::Severity::Error, "E_ATTR",
                           "pad pads length must be 2*rank", np));
      }
      for (int64_t p : pads) {
        if (p < 0) {
          diags.push_back(mk(Diagnostic::Severity::Error, "E_ATTR",
                             "pad pads must be non-negative", np));
          break;
        }
      }
    }
  } else if (node.op == "unsqueeze") {
    bool has_axes = attr_has(node.attrs, "axes");
    bool has_axis = attr_has(node.attrs, "axis");
    if (!has_axes && !has_axis) {
      diags.push_back(mk(Diagnostic::Severity::Error, "E_ATTR_MISSING",
                         "unsqueeze requires axes or axis", np));
    } else if (has_axes) {
      check_attr_kind(node.attrs, "axes", "ints", false, node, diags);
    } else {
      check_attr_kind(node.attrs, "axis", "int", false, node, diags);
    }
  } else if (node.op == "squeeze") {
    if (attr_has(node.attrs, "axes"))
      check_attr_kind(node.attrs, "axes", "ints", false, node, diags);
    if (attr_has(node.attrs, "axis"))
      check_attr_kind(node.attrs, "axis", "int", false, node, diags);
  } else if (node.op == "flatten") {
    if (attr_has(node.attrs, "start_dim"))
      check_attr_kind(node.attrs, "start_dim", "int", false, node, diags);
    if (attr_has(node.attrs, "end_dim"))
      check_attr_kind(node.attrs, "end_dim", "int", false, node, diags);
  } else if (node.op == "scale") {
    if (node.inputs.size() == 1 && !attr_has(node.attrs, "scale") &&
        !attr_has(node.attrs, "value")) {
      diags.push_back(mk(Diagnostic::Severity::Error, "E_ATTR_MISSING",
                         "scale requires scale attribute or second input", np));
    }
    if (attr_has(node.attrs, "scale")) {
      if (!attr_is_float(node.attrs, "scale") &&
          !attr_is_int(node.attrs, "scale")) {
        diags.push_back(mk(Diagnostic::Severity::Error, "E_ATTR_TYPE",
                           "scale attribute must be numeric", np));
      }
    }
  } else if (node.op == "dropout") {
    if (attr_has(node.attrs, "rate")) {
      if (!attr_is_float(node.attrs, "rate") &&
          !attr_is_int(node.attrs, "rate")) {
        diags.push_back(mk(Diagnostic::Severity::Error, "E_ATTR_TYPE",
                           "dropout rate must be numeric", np));
      } else {
        double r = attr_get_float(node.attrs, "rate", 0.0);
        if (r < 0.0 || r >= 1.0) {
          diags.push_back(mk(Diagnostic::Severity::Error, "E_ATTR",
                             "dropout rate must be in [0,1)", np));
        }
      }
    }
  } else if (node.op == "constant" || node.op == "input") {
    if (attr_has(node.attrs, "dtype")) {
      if (check_attr_kind(node.attrs, "dtype", "string", false, node, diags)) {
        if (dtype_from_string(attr_get_string(node.attrs, "dtype")) ==
            DType::UNKNOWN) {
          diags.push_back(mk(Diagnostic::Severity::Error, "E_ATTR",
                             node.op + " dtype is unknown", np));
        }
      }
    }
    if (attr_has(node.attrs, "shape")) {
      if (check_attr_kind(node.attrs, "shape", "ints", false, node, diags)) {
        for (int64_t d : attr_get_ints(node.attrs, "shape")) {
          if (d < (node.op == "constant" ? 0 : -1)) {
            diags.push_back(mk(Diagnostic::Severity::Error, "E_ATTR",
                               node.op + " shape dimension invalid", np));
            break;
          }
        }
      }
    }
  }
}

}  // namespace

VerifyResult verify_graph(const IRGraph& g, const VerifyOptions& options) {
  VerifyResult res;
  std::vector<Diagnostic>& diags = res.diagnostics;

  // 1. Values.
  for (size_t i = 0; i < g.values.size(); ++i) {
    const IRValue& v = g.values[i];
    ValueId vid = static_cast<ValueId>(i);
    if (v.id != vid) {
      diags.push_back(mk(Diagnostic::Severity::Error, "E_VALUE_ID",
                         "value id does not match its index", nullptr, vid));
    }
    if (v.type.dtype == DType::UNKNOWN) {
      diags.push_back(mk(Diagnostic::Severity::Error, "E_DTYPE",
                         "value '" + v.name + "' has unresolved dtype", nullptr,
                         vid));
    }
    for (int64_t d : v.type.shape) {
      if (d < -1) {
        diags.push_back(mk(Diagnostic::Severity::Error, "E_SHAPE",
                           "value '" + v.name + "' has invalid dimension", nullptr,
                           vid));
        break;
      }
    }
    if (v.is_constant) {
      const ConstantEntry* ce = g.constants.get(v.constant_id);
      if (!ce) {
        diags.push_back(mk(Diagnostic::Severity::Error, "E_CONST_REF",
                           "constant value '" + v.name +
                               "' references missing pool entry",
                           nullptr, vid));
      } else {
        if (v.type.dtype != ce->type.dtype ||
            v.type.shape != ce->type.shape) {
          diags.push_back(mk(Diagnostic::Severity::Error, "E_CONST_TYPE",
                             "constant value type " + v.type.str() +
                                 " differs from pool entry " +
                                 ce->type.str(),
                             nullptr, vid));
        }
        if (!ce->type.is_fully_static()) {
          diags.push_back(mk(Diagnostic::Severity::Error, "E_CONST_SHAPE",
                             "constant pool entry has non-static type", nullptr,
                             vid));
        }
      }
      if (v.producer != kInvalidNode) {
        diags.push_back(mk(Diagnostic::Severity::Error, "E_CONST_PRODUCED",
                           "constant value '" + v.name +
                               "' must not have a producer node",
                           nullptr, vid));
      }
    }
    if (v.producer != kInvalidNode) {
      if (v.producer >= g.nodes.size()) {
        diags.push_back(mk(Diagnostic::Severity::Error, "E_PRODUCER_REF",
                           "value '" + v.name +
                               "' references missing producer node",
                           nullptr, vid));
      } else {
        const IRNode& pn = g.nodes[v.producer];
        if (std::find(pn.outputs.begin(), pn.outputs.end(), vid) ==
            pn.outputs.end()) {
          diags.push_back(mk(Diagnostic::Severity::Error, "E_PRODUCER",
                             "value '" + v.name +
                                 "' producer field disagrees with node outputs",
                             nullptr, vid));
        }
      }
    }
  }

  // 2. Constant pool.
  g.constants.validate(diags);

  // 3. Nodes.
  std::set<ValueId> declared_inputs(g.inputs.begin(), g.inputs.end());
  std::vector<NodeId> actual_producer(g.values.size(), kInvalidNode);
  for (size_t ni = 0; ni < g.nodes.size(); ++ni) {
    const IRNode& node = g.nodes[ni];
    NodeId nid = static_cast<NodeId>(ni);
    if (node.id != nid) {
      diags.push_back(mk(Diagnostic::Severity::Error, "E_NODE_ID",
                         "node id does not match its index", &node));
    }
    const OpInfo* info = find_op(node.op);
    if (!info) {
      diags.push_back(mk(Diagnostic::Severity::Error, "E_OP",
                         "operation '" + node.op + "' is not in the op registry",
                         &node));
    } else {
      int in_n = static_cast<int>(node.inputs.size());
      int out_n = static_cast<int>(node.outputs.size());
      if (in_n < info->min_inputs ||
          (info->max_inputs >= 0 && in_n > info->max_inputs)) {
        std::ostringstream ss;
        ss << "op '" << node.op << "' input arity " << in_n << " outside ["
           << info->min_inputs << "," << info->max_inputs << "]";
        diags.push_back(mk(Diagnostic::Severity::Error, "E_ARITY", ss.str(),
                           &node));
      }
      if (out_n < info->min_outputs ||
          (info->max_outputs >= 0 && out_n > info->max_outputs)) {
        std::ostringstream ss;
        ss << "op '" << node.op << "' output arity " << out_n << " outside ["
           << info->min_outputs << "," << info->max_outputs << "]";
        diags.push_back(mk(Diagnostic::Severity::Error, "E_ARITY", ss.str(),
                           &node));
      }
    }
    if (node.op.empty()) {
      diags.push_back(mk(Diagnostic::Severity::Error, "E_OP",
                         "node has empty op name", &node));
    }
    for (ValueId in : node.inputs) {
      if (in >= g.values.size()) {
        diags.push_back(mk(Diagnostic::Severity::Error, "E_INPUT_REF",
                           "node references missing input value", &node, in));
        continue;
      }
      const IRValue& iv = g.values[in];
      if (!iv.is_constant && iv.producer == kInvalidNode &&
          declared_inputs.count(in) == 0) {
        diags.push_back(mk(Diagnostic::Severity::Error, "E_INPUT_UNDEFINED",
                           "node input value '" + iv.name +
                               "' is not a graph input, constant, or produced",
                           &node, in));
      }
    }
    std::set<ValueId> node_outs;
    for (ValueId out : node.outputs) {
      if (out >= g.values.size()) {
        diags.push_back(mk(Diagnostic::Severity::Error, "E_OUTPUT_REF",
                           "node references missing output value", &node, out));
        continue;
      }
      if (!node_outs.insert(out).second) {
        diags.push_back(mk(Diagnostic::Severity::Error, "E_DUP_OUTPUT",
                           "node lists the same output value twice", &node,
                           out));
      }
      if (g.values[out].is_constant) {
        diags.push_back(mk(Diagnostic::Severity::Error, "E_CONST_PRODUCED",
                           "node produces a value marked constant", &node,
                           out));
      }
      if (actual_producer[out] != kInvalidNode &&
          actual_producer[out] != nid) {
        std::ostringstream ss;
        ss << "value produced by both node " << actual_producer[out]
           << " and node " << nid;
        diags.push_back(mk(Diagnostic::Severity::Error, "E_DUP_PRODUCER",
                           ss.str(), &node, out));
      }
      actual_producer[out] = nid;
    }
    if (options.check_attributes) validate_node_attrs(g, node, diags);

    bool skip_self_typed =
        (node.op == "input" || node.op == "constant") &&
        !attr_has(node.attrs, "shape") && !attr_has(node.attrs, "dtype");
    if (options.check_types && info && !skip_self_typed) {
      std::vector<TensorType> input_types;
      input_types.reserve(node.inputs.size());
      bool inputs_ok = true;
      for (ValueId in : node.inputs) {
        const IRValue* v = g.find_value(in);
        if (!v) {
          inputs_ok = false;
          break;
        }
        input_types.push_back(v->type);
      }
      if (inputs_ok) {
        std::vector<TensorType> expected;
        std::vector<Diagnostic> lower_diags;
        bool ok = infer_op_types(node.op, input_types, node.attrs,
                                 node.outputs.size(), expected, lower_diags);
        for (auto& d : lower_diags) {
          if (d.node == kInvalidNode) d.node = nid;
          if (!d.loc.valid()) d.loc = node.loc;
          diags.push_back(std::move(d));
        }
        if (ok && expected.size() != node.outputs.size()) {
          std::ostringstream ss;
          ss << "op '" << node.op << "' inferred " << expected.size()
             << " outputs, node declares " << node.outputs.size();
          diags.push_back(mk(Diagnostic::Severity::Error, "E_ARITY", ss.str(),
                             &node));
        }
        if (ok && expected.size() == node.outputs.size()) {
          for (size_t oi = 0; oi < node.outputs.size(); ++oi) {
            const IRValue* ov = g.find_value(node.outputs[oi]);
            if (!ov) continue;
            const TensorType& exp = expected[oi];
            const TensorType& act = ov->type;
            bool mismatch = !types_compatible(act, exp);
            if (!mismatch && act.dtype == DType::UNKNOWN &&
                exp.dtype != DType::UNKNOWN)
              mismatch = true;
            if (!mismatch && act.dtype != DType::UNKNOWN &&
                exp.dtype != DType::UNKNOWN && act.dtype != exp.dtype)
              mismatch = true;
            if (mismatch) {
              std::ostringstream ss;
              ss << "output type mismatch for op '" << node.op << "': actual "
                 << act.str() << ", inferred " << exp.str();
              diags.push_back(mk(Diagnostic::Severity::Error,
                                 "E_TYPE_MISMATCH", ss.str(), &node,
                                 node.outputs[oi]));
            }
          }
        }
      }
    }
  }

  // 3b. Producer field consistency after scanning all nodes.
  for (size_t i = 0; i < g.values.size(); ++i) {
    const IRValue& v = g.values[i];
    if (v.is_constant) continue;
    NodeId ap = i < actual_producer.size() ? actual_producer[i] : kInvalidNode;
    if (ap != kInvalidNode && v.producer != ap) {
      diags.push_back(mk(Diagnostic::Severity::Error, "E_PRODUCER",
                         "value '" + v.name +
                             "' producer field is stale or missing",
                         nullptr, static_cast<ValueId>(i)));
    }
  }

  // 4. Input/output contract.
  std::set<ValueId> input_set;
  for (ValueId id : g.inputs) {
    const IRValue* v = g.find_value(id);
    if (!v) {
      diags.push_back(mk(Diagnostic::Severity::Error, "E_INPUT_REF",
                         "graph input references missing value", nullptr, id));
      continue;
    }
    if (!input_set.insert(id).second) {
      diags.push_back(mk(Diagnostic::Severity::Error, "E_INPUT_DUP",
                         "duplicate graph input value", nullptr, id));
    }
    if (v->producer != kInvalidNode ||
        (id < actual_producer.size() && actual_producer[id] != kInvalidNode)) {
      diags.push_back(mk(Diagnostic::Severity::Error, "E_INPUT_PRODUCED",
                         "graph input '" + v->name + "' is produced by a node",
                         nullptr, id));
    }
    if (v->is_constant) {
      diags.push_back(mk(Diagnostic::Severity::Error, "E_INPUT_CONSTANT",
                         "graph input '" + v->name + "' is marked constant",
                         nullptr, id));
    }
  }
  std::set<ValueId> output_set;
  for (ValueId id : g.outputs) {
    const IRValue* v = g.find_value(id);
    if (!v) {
      diags.push_back(mk(Diagnostic::Severity::Error, "E_OUTPUT_REF",
                         "graph output references missing value", nullptr, id));
      continue;
    }
    if (!output_set.insert(id).second) {
      diags.push_back(mk(Diagnostic::Severity::Error, "E_OUTPUT_DUP",
                         "duplicate graph output value", nullptr, id));
    }
    bool defined = v->producer != kInvalidNode || v->is_constant ||
                   input_set.count(id) != 0 ||
                   (id < actual_producer.size() &&
                    actual_producer[id] != kInvalidNode);
    if (!defined) {
      diags.push_back(mk(Diagnostic::Severity::Error, "E_OUTPUT_UNDEFINED",
                         "graph output '" + v->name +
                             "' is not defined by an input, constant, or node",
                         nullptr, id));
    }
  }
  if (g.outputs.empty() && !g.nodes.empty()) {
    diags.push_back(mk(Diagnostic::Severity::Warning, "W_OUTPUT_EMPTY",
                       "graph has nodes but no declared outputs"));
  }

  // 5. Topological order / cycles.
  {
    std::vector<NodeId> order;
    std::string err;
    if (!g.toposort(order, &err)) {
      diags.push_back(mk(Diagnostic::Severity::Error, "E_CYCLE",
                         err.empty() ? "cycle detected" : err));
    }
    for (size_t i = 0; i < g.nodes.size(); ++i) {
      const IRNode& node = g.nodes[i];
      for (ValueId in : node.inputs) {
        if (in >= g.values.size()) continue;
        NodeId p = g.values[in].producer;
        if (p == kInvalidNode || p >= g.nodes.size()) continue;
        if (p == node.id) {
          diags.push_back(mk(Diagnostic::Severity::Error, "E_CYCLE",
                             "node consumes a value it produces", &node));
        } else if (p > node.id) {
          diags.push_back(mk(Diagnostic::Severity::Error, "E_TOPO",
                             "node consumes a value from a later node", &node));
        }
      }
    }
  }

  // 6. Optional orphan check (only reported when disallowed).
  if (!options.allow_orphan_values) {
    std::vector<uint8_t> used(g.values.size(), 0);
    for (ValueId id : g.inputs)
      if (id < used.size()) used[id] = 1;
    for (ValueId id : g.outputs)
      if (id < used.size()) used[id] = 1;
    for (const auto& n : g.nodes) {
      for (ValueId in : n.inputs)
        if (in < used.size()) used[in] = 1;
      for (ValueId out : n.outputs)
        if (out < used.size()) used[out] = 1;
    }
    for (const auto& v : g.values) {
      if (v.id < used.size() && !used[v.id]) {
        diags.push_back(mk(Diagnostic::Severity::Warning, "W_ORPHAN_VALUE",
                           "value '" + v.name + "' is unreferenced", nullptr,
                           v.id));
      }
    }
  }

  if (options.max_diagnostics > 0 &&
      diags.size() > options.max_diagnostics) {
    diags.resize(options.max_diagnostics);
  }
  return res;
}

}  // namespace ir
}  // namespace qwan
