#include "lowering.hpp"

#include <algorithm>
#include <cstring>
#include <limits>
#include <map>
#include <set>
#include <sstream>
#include <unordered_map>
#include <utility>

namespace qwan {
namespace ir {

namespace {

Diagnostic make_diag(Diagnostic::Severity sev, const std::string& code,
                     const std::string& msg) {
  Diagnostic d;
  d.severity = sev;
  d.code = code;
  d.message = msg;
  return d;
}

bool fail(std::vector<Diagnostic>& diags, const std::string& code,
          const std::string& msg) {
  diags.push_back(make_diag(Diagnostic::Severity::Error, code, msg));
  return false;
}

int64_t normalize_axis(int64_t axis, int64_t rank, bool& ok) {
  ok = true;
  if (rank < 0) return axis;
  if (axis < 0) axis += rank;
  if (axis < 0 || axis >= rank) {
    ok = false;
    return 0;
  }
  return axis;
}

bool is_binary_elementwise(const std::string& op) {
  return op == "add" || op == "sub" || op == "mul" || op == "div" ||
         op == "maximum" || op == "minimum" || op == "pow" ||
         op == "equal" || op == "greater" || op == "less" ||
         op == "logical_and" || op == "logical_or" || op == "bias_add" ||
         op == "residual_add";
}

bool is_unary_same_shape(const std::string& op) {
  return op == "neg" || op == "abs" || op == "exp" || op == "log" ||
         op == "sqrt" || op == "tanh" || op == "sigmoid" || op == "relu" ||
         op == "gelu" || op == "silu" || op == "softmax" || op == "dropout" ||
         op == "copy" || op == "identity" || op == "output" ||
         op == "batch_norm";
}

bool is_compare(const std::string& op) {
  return op == "equal" || op == "greater" || op == "less" ||
         op == "logical_and" || op == "logical_or";
}

bool infer_linear_like(const std::string& op, const std::vector<TensorType>& in,
                       const AttrMap& attrs, std::vector<TensorType>& out,
                       std::vector<Diagnostic>& diags) {
  if (in.size() < 2 || in.size() > 3) {
    return fail(diags, "E_ARITY",
                op + " expects 2 or 3 inputs (x, weight[, bias])");
  }
  const TensorType& x = in[0];
  const TensorType& w = in[1];
  if (x.shape.empty()) {
    return fail(diags, "E_SHAPE", op + " input x must have rank >= 1");
  }
  if (w.shape.size() != 2) {
    return fail(diags, "E_SHAPE", op + " weight must be rank 2");
  }
  std::string layout = attr_get_string(attrs, "weight_layout", "out_in");
  bool transposed = attr_get_bool(attrs, "transposed", false);
  if (transposed) layout = "in_out";
  if (layout != "out_in" && layout != "in_out") {
    return fail(diags, "E_ATTR",
                op + " weight_layout must be 'out_in' or 'in_out'");
  }
  int64_t in_dim = layout == "in_out" ? w.shape[0] : w.shape[1];
  int64_t out_dim = layout == "in_out" ? w.shape[1] : w.shape[0];
  int64_t x_last = x.shape.back();
  if (x_last >= 0 && in_dim >= 0 && x_last != in_dim) {
    std::ostringstream ss;
    ss << op << " input last dim " << x_last
       << " does not match weight input dim " << in_dim;
    return fail(diags, "E_SHAPE", ss.str());
  }
  DType dt = promote_dtype(x.dtype, w.dtype);
  TensorType y = x;
  y.shape.back() = out_dim;
  y.dtype = dt;
  if (in.size() == 3) {
    const TensorType& b = in[2];
    if (!is_broadcastable_to(b.shape, y.shape)) {
      return fail(diags, "E_SHAPE", op + " bias is not broadcastable to output");
    }
    if (!b.shape.empty()) {
      int64_t b_last = b.shape.back();
      if (b_last >= 0 && out_dim >= 0 && b_last != out_dim && b_last != 1) {
        return fail(diags, "E_SHAPE",
                    op + " bias last dim does not match output dim");
      }
    }
    dt = promote_dtype(dt, b.dtype);
    y.dtype = dt;
  }
  if (op == "fused_linear_activation") {
    std::string act = attr_get_string(attrs, "activation", "");
    if (act != "relu" && act != "gelu" && act != "silu") {
      return fail(diags, "E_ATTR",
                  "fused_linear_activation requires activation relu|gelu|silu");
    }
  }
  // If multiple outputs are declared, fill extra with y for robustness; arity
  // check later reports mismatch.
  out.assign(1, y);
  return true;
}

}  // namespace

// ---------------------------------------------------------------------------
// Shape / dtype inference
// ---------------------------------------------------------------------------
bool infer_op_types(const std::string& op, const std::vector<TensorType>& in,
                    const AttrMap& attrs, size_t declared_outputs,
                    std::vector<TensorType>& outputs,
                    std::vector<Diagnostic>& diags) {
  outputs.clear();
  const OpInfo* info = find_op(op);
  if (!info) {
    return fail(diags, "E_OP", "unknown operation '" + op + "'");
  }
  if (static_cast<int>(in.size()) < info->min_inputs ||
      (info->max_inputs >= 0 &&
       static_cast<int>(in.size()) > info->max_inputs)) {
    std::ostringstream ss;
    ss << op << " input arity " << in.size() << " not in ["
       << info->min_inputs << "," << info->max_inputs << "]";
    return fail(diags, "E_ARITY", ss.str());
  }

  const size_t nout =
      declared_outputs > 0 ? declared_outputs
                           : static_cast<size_t>(std::max(1, info->min_outputs));

  // Ops with custom output counts / shapes.
  if (op == "constant") {
    DType dt = DType::F32;
    if (attr_has(attrs, "dtype")) {
      if (!attr_is_string(attrs, "dtype")) {
        return fail(diags, "E_ATTR", op + " dtype must be a string");
      }
      dt = dtype_from_string(attr_get_string(attrs, "dtype"));
      if (dt == DType::UNKNOWN) {
        return fail(diags, "E_ATTR", op + " has unknown dtype");
      }
    }
    std::vector<int64_t> shape;
    if (attr_has(attrs, "shape")) {
      if (!attr_is_ints(attrs, "shape")) {
        return fail(diags, "E_ATTR", op + " shape must be an int list");
      }
      shape = attr_get_ints(attrs, "shape");
      for (int64_t d : shape) {
        if (d < 0) {
          return fail(diags, "E_SHAPE", op + " shape must be static");
        }
      }
    }
    std::string dev = attr_get_string(attrs, "device", "cpu");
    outputs.push_back(TensorType(dt, shape, dev));
    return true;
  }
  if (op == "input") {
    DType dt = DType::F32;
    if (attr_has(attrs, "dtype")) {
      dt = dtype_from_string(attr_get_string(attrs, "dtype"));
      if (dt == DType::UNKNOWN) {
        return fail(diags, "E_ATTR", op + " has unknown dtype");
      }
    }
    std::vector<int64_t> shape = attr_get_ints(attrs, "shape", {});
    std::string dev = attr_get_string(attrs, "device", "cpu");
    outputs.push_back(TensorType(dt, shape, dev));
    return true;
  }
  if (op == "split") {
    if (in.size() != 1) {
      return fail(diags, "E_ARITY", "split expects 1 input");
    }
    int64_t rank = static_cast<int64_t>(in[0].shape.size());
    bool axis_ok = false;
    int64_t axis = normalize_axis(attr_get_int(attrs, "axis", -1), rank,
                                  axis_ok);
    if (!axis_ok) return fail(diags, "E_ATTR", "split axis out of range");
    std::vector<int64_t> sizes;
    if (attr_has(attrs, "sizes")) {
      if (!attr_is_ints(attrs, "sizes"))
        return fail(diags, "E_ATTR", "split sizes must be ints");
      sizes = attr_get_ints(attrs, "sizes");
    } else if (attr_has(attrs, "split")) {
      if (!attr_is_ints(attrs, "split"))
        return fail(diags, "E_ATTR", "split split attr must be ints");
      sizes = attr_get_ints(attrs, "split");
    }
    int64_t num_outputs = attr_get_int(attrs, "num_outputs", 0);
    size_t count = nout;
    if (!sizes.empty()) {
      if (declared_outputs > 0 && declared_outputs != sizes.size()) {
        return fail(diags, "E_ARITY",
                    "split output count does not match sizes length");
      }
      count = sizes.size();
    } else if (num_outputs > 0) {
      if (declared_outputs > 0 && declared_outputs !=
                                      static_cast<size_t>(num_outputs)) {
        return fail(diags, "E_ARITY",
                    "split output count does not match num_outputs");
      }
      count = static_cast<size_t>(num_outputs);
    } else if (declared_outputs == 0) {
      return fail(diags, "E_ATTR",
                  "split requires sizes, split, or num_outputs");
    }
    if (count == 0) return fail(diags, "E_ATTR", "split has zero outputs");
    if (info->max_outputs >= 0 &&
        static_cast<int>(count) > info->max_outputs) {
      return fail(diags, "E_ARITY", "split has too many outputs");
    }
    int64_t dim = in[0].shape[static_cast<size_t>(axis)];
    if (!sizes.empty()) {
      int64_t sum = 0;
      bool any_dyn = false;
      for (int64_t s : sizes) {
        if (s < 0) {
          any_dyn = true;
          continue;
        }
        sum += s;
      }
      if (!any_dyn && dim >= 0 && sum != dim) {
        return fail(diags, "E_SHAPE",
                    "split sizes sum does not match axis dimension");
      }
    }
    for (size_t i = 0; i < count; ++i) {
      TensorType t = in[0];
      if (!sizes.empty()) {
        t.shape[static_cast<size_t>(axis)] = sizes[i];
      } else if (dim >= 0 && dim % static_cast<int64_t>(count) == 0 &&
                 num_outputs > 0) {
        t.shape[static_cast<size_t>(axis)] = dim / static_cast<int64_t>(count);
      } else if (num_outputs > 0) {
        t.shape[static_cast<size_t>(axis)] = -1;
      } else if (declared_outputs > 0) {
        t.shape[static_cast<size_t>(axis)] = -1;
      } else {
        t.shape[static_cast<size_t>(axis)] = dim;
      }
      outputs.push_back(t);
    }
    return true;
  }

  if (static_cast<int>(nout) < info->min_outputs ||
      (info->max_outputs >= 0 &&
       static_cast<int>(nout) > info->max_outputs)) {
    std::ostringstream ss;
    ss << op << " output arity " << nout << " not in [" << info->min_outputs
       << "," << info->max_outputs << "]";
    return fail(diags, "E_ARITY", ss.str());
  }

  if (is_binary_elementwise(op)) {
    if (in.size() != 2) return fail(diags, "E_ARITY", op + " expects 2 inputs");
    std::vector<int64_t> bs;
    if (!broadcast_shapes(in[0].shape, in[1].shape, bs)) {
      return fail(diags, "E_SHAPE", op + " inputs are not broadcastable");
    }
    DType dt = is_compare(op) ? DType::BOOL
                              : promote_dtype(in[0].dtype, in[1].dtype);
    std::string dev = !in[0].device.empty() ? in[0].device : in[1].device;
    outputs.push_back(TensorType(dt, bs, dev));
    return true;
  }

  if (is_unary_same_shape(op)) {
    if (in.empty()) return fail(diags, "E_ARITY", op + " expects input");
    outputs.push_back(in[0]);
    return true;
  }

  if (op == "scale") {
    if (in.empty() || in.size() > 2)
      return fail(diags, "E_ARITY", "scale expects 1 or 2 inputs");
    if (in.size() == 1) {
      if (!attr_has(attrs, "scale") && !attr_has(attrs, "value")) {
        return fail(diags, "E_ATTR", "scale requires a scale attribute");
      }
      outputs.push_back(in[0]);
      return true;
    }
    std::vector<int64_t> bs;
    if (!broadcast_shapes(in[0].shape, in[1].shape, bs))
      return fail(diags, "E_SHAPE", "scale inputs are not broadcastable");
    outputs.push_back(
        TensorType(promote_dtype(in[0].dtype, in[1].dtype), bs,
                   in[0].device.empty() ? in[1].device : in[0].device));
    return true;
  }

  if (op == "matmul") {
    if (in.size() != 2) return fail(diags, "E_ARITY", "matmul expects 2 inputs");
    if (in[0].shape.size() < 2 || in[1].shape.size() < 2) {
      return fail(diags, "E_SHAPE", "matmul inputs must have rank >= 2");
    }
    const auto& a = in[0].shape;
    const auto& b = in[1].shape;
    int64_t k1 = a[a.size() - 1];
    int64_t k2 = b[b.size() - 2];
    if (k1 >= 0 && k2 >= 0 && k1 != k2) {
      return fail(diags, "E_SHAPE", "matmul inner dimensions mismatch");
    }
    std::vector<int64_t> ab(a.begin(), a.end() - 2);
    std::vector<int64_t> bb(b.begin(), b.end() - 2);
    std::vector<int64_t> batch;
    if (!broadcast_shapes(ab, bb, batch)) {
      return fail(diags, "E_SHAPE", "matmul batch dimensions mismatch");
    }
    std::vector<int64_t> shape = batch;
    shape.push_back(a[a.size() - 2]);
    shape.push_back(b[b.size() - 1]);
    outputs.push_back(TensorType(promote_dtype(in[0].dtype, in[1].dtype),
                                 shape,
                                 in[0].device.empty() ? in[1].device
                                                      : in[0].device));
    return true;
  }

  if (op == "linear" || op == "fused_linear_activation") {
    if (!infer_linear_like(op, in, attrs, outputs, diags)) return false;
    if (nout > outputs.size()) {
      TensorType y = outputs[0];
      outputs.resize(nout, y);
    }
    return true;
  }

  if (op == "embedding") {
    if (in.size() != 2)
      return fail(diags, "E_ARITY", "embedding expects 2 inputs");
    if (in[1].shape.size() != 2)
      return fail(diags, "E_SHAPE", "embedding table must be rank 2");
    std::vector<int64_t> shape = in[0].shape;
    shape.push_back(in[1].shape[1]);
    outputs.push_back(TensorType(in[1].dtype, shape, in[1].device));
    return true;
  }

  if (op == "layernorm" || op == "rmsnorm") {
    if (in.empty() || in.size() > 3)
      return fail(diags, "E_ARITY", op + " expects 1 to 3 inputs");
    if (in[0].shape.empty())
      return fail(diags, "E_SHAPE", op + " input must have rank >= 1");
    DType dt = in[0].dtype;
    int64_t d = in[0].shape.back();
    for (size_t i = 1; i < in.size(); ++i) {
      if (!is_broadcastable_to(in[i].shape, in[0].shape)) {
        return fail(diags, "E_SHAPE",
                    op + " parameter is not broadcastable to input");
      }
      if (!in[i].shape.empty() && in[i].shape.back() >= 0 && d >= 0 &&
          in[i].shape.back() != d && in[i].shape.back() != 1) {
        return fail(diags, "E_SHAPE",
                    op + " parameter last dim does not match input");
      }
      dt = promote_dtype(dt, in[i].dtype);
    }
    TensorType y = in[0];
    y.dtype = dt;
    outputs.push_back(y);
    return true;
  }

  if (op == "transpose" || op == "permute") {
    if (in.size() != 1)
      return fail(diags, "E_ARITY", op + " expects 1 input");
    int64_t rank = static_cast<int64_t>(in[0].shape.size());
    std::vector<int64_t> perm;
    if (attr_has(attrs, "perm")) {
      if (!attr_is_ints(attrs, "perm"))
        return fail(diags, "E_ATTR", op + " perm must be an int list");
      perm = attr_get_ints(attrs, "perm");
      if (static_cast<int64_t>(perm.size()) != rank)
        return fail(diags, "E_ATTR", op + " perm rank mismatch");
      std::vector<uint8_t> seen(static_cast<size_t>(rank), 0);
      for (int64_t p : perm) {
        bool ok = false;
        int64_t np = normalize_axis(p, rank, ok);
        if (!ok || seen[static_cast<size_t>(np)])
          return fail(diags, "E_ATTR", op + " perm is not a permutation");
        seen[static_cast<size_t>(np)] = 1;
      }
    } else {
      for (int64_t i = rank - 1; i >= 0; --i) perm.push_back(i);
    }
    std::vector<int64_t> shape;
    shape.reserve(perm.size());
    for (int64_t p : perm) {
      int64_t np = p < 0 ? p + rank : p;
      shape.push_back(in[0].shape[static_cast<size_t>(np)]);
    }
    outputs.push_back(TensorType(in[0].dtype, shape, in[0].device));
    return true;
  }

  if (op == "reshape") {
    if (in.size() != 1) return fail(diags, "E_ARITY", "reshape expects 1 input");
    std::vector<int64_t> shape;
    if (attr_has(attrs, "shape")) {
      if (!attr_is_ints(attrs, "shape"))
        return fail(diags, "E_ATTR", "reshape shape must be ints");
      shape = attr_get_ints(attrs, "shape");
    } else if (attr_has(attrs, "dims")) {
      if (!attr_is_ints(attrs, "dims"))
        return fail(diags, "E_ATTR", "reshape dims must be ints");
      shape = attr_get_ints(attrs, "dims");
    } else {
      return fail(diags, "E_ATTR", "reshape requires shape attribute");
    }
    int neg = -1;
    int64_t known = 1;
    bool dyn = false;
    for (size_t i = 0; i < shape.size(); ++i) {
      if (shape[i] < -1)
        return fail(diags, "E_SHAPE", "reshape dim must be >= -1");
      if (shape[i] == -1) {
        if (neg >= 0)
          return fail(diags, "E_SHAPE", "reshape has multiple -1 dims");
        neg = static_cast<int>(i);
      } else if (shape[i] < 0) {
        dyn = true;
      } else {
        if (known > 0 && shape[i] != 0 &&
            known > std::numeric_limits<int64_t>::max() / shape[i]) {
          dyn = true;
        } else {
          known *= shape[i];
        }
      }
    }
    int64_t in_n = in[0].numel();
    if (in_n >= 0) {
      if (neg >= 0) {
        if (known == 0) {
          if (in_n != 0)
            return fail(diags, "E_SHAPE", "cannot infer reshape -1 dim");
          shape[static_cast<size_t>(neg)] = 0;
        } else {
          if (in_n % known != 0)
            return fail(diags, "E_SHAPE",
                        "reshape element count is not divisible");
          shape[static_cast<size_t>(neg)] = in_n / known;
        }
      } else if (!dyn && known != in_n) {
        return fail(diags, "E_SHAPE",
                    "reshape element count does not match input");
      }
    }
    outputs.push_back(TensorType(in[0].dtype, shape, in[0].device));
    return true;
  }

  if (op == "cast") {
    if (in.size() != 1) return fail(diags, "E_ARITY", "cast expects 1 input");
    std::string name;
    if (attr_has(attrs, "dtype")) {
      if (!attr_is_string(attrs, "dtype"))
        return fail(diags, "E_ATTR", "cast dtype must be a string");
      name = attr_get_string(attrs, "dtype");
    } else if (attr_has(attrs, "to")) {
      if (!attr_is_string(attrs, "to"))
        return fail(diags, "E_ATTR", "cast to must be a string");
      name = attr_get_string(attrs, "to");
    } else {
      return fail(diags, "E_ATTR", "cast requires dtype attribute");
    }
    DType dt = dtype_from_string(name);
    if (dt == DType::UNKNOWN)
      return fail(diags, "E_ATTR", "cast has unknown target dtype");
    outputs.push_back(TensorType(dt, in[0].shape, in[0].device));
    return true;
  }

  if (op == "concat") {
    if (in.empty()) return fail(diags, "E_ARITY", "concat expects inputs");
    int64_t rank = static_cast<int64_t>(in[0].shape.size());
    bool ok = false;
    int64_t axis = normalize_axis(attr_get_int(attrs, "axis", 0), rank, ok);
    if (!ok) return fail(diags, "E_ATTR", "concat axis out of range");
    DType dt = in[0].dtype;
    std::vector<int64_t> shape = in[0].shape;
    int64_t sum = shape[static_cast<size_t>(axis)];
    bool any_dyn = sum < 0;
    for (size_t i = 1; i < in.size(); ++i) {
      if (in[i].shape.size() != in[0].shape.size())
        return fail(diags, "E_SHAPE", "concat rank mismatch");
      for (size_t d = 0; d < in[i].shape.size(); ++d) {
        if (static_cast<int64_t>(d) == axis) continue;
        int64_t a = shape[d];
        int64_t b = in[i].shape[d];
        if (a >= 0 && b >= 0 && a != b)
          return fail(diags, "E_SHAPE",
                      "concat non-axis dimensions mismatch");
        if (a < 0 && b >= 0) shape[d] = b;
      }
      int64_t b = in[i].shape[static_cast<size_t>(axis)];
      if (b < 0) {
        any_dyn = true;
      } else if (!any_dyn) {
        sum += b;
      }
      dt = promote_dtype(dt, in[i].dtype);
    }
    shape[static_cast<size_t>(axis)] = any_dyn ? -1 : sum;
    outputs.push_back(TensorType(dt, shape, in[0].device));
    return true;
  }

  if (op == "slice") {
    if (in.size() != 1) return fail(diags, "E_ARITY", "slice expects 1 input");
    if (!attr_is_ints(attrs, "axes") || !attr_is_ints(attrs, "starts") ||
        !attr_is_ints(attrs, "ends")) {
      return fail(diags, "E_ATTR",
                  "slice requires axes, starts, and ends int lists");
    }
    auto axes = attr_get_ints(attrs, "axes");
    auto starts = attr_get_ints(attrs, "starts");
    auto ends = attr_get_ints(attrs, "ends");
    if (axes.size() != starts.size() || axes.size() != ends.size())
      return fail(diags, "E_ATTR", "slice attribute lengths differ");
    int64_t rank = static_cast<int64_t>(in[0].shape.size());
    std::vector<int64_t> shape = in[0].shape;
    for (size_t i = 0; i < axes.size(); ++i) {
      bool ok = false;
      int64_t ax = normalize_axis(axes[i], rank, ok);
      if (!ok) return fail(diags, "E_ATTR", "slice axis out of range");
      int64_t dim = shape[static_cast<size_t>(ax)];
      if (dim < 0) {
        shape[static_cast<size_t>(ax)] = -1;
        continue;
      }
      int64_t s = starts[i] < 0 ? starts[i] + dim : starts[i];
      int64_t e = ends[i] < 0 ? ends[i] + dim : ends[i];
      s = std::max<int64_t>(0, std::min(s, dim));
      e = std::max<int64_t>(0, std::min(e, dim));
      shape[static_cast<size_t>(ax)] = e > s ? e - s : 0;
    }
    outputs.push_back(TensorType(in[0].dtype, shape, in[0].device));
    return true;
  }

  if (op == "gather") {
    if (in.size() != 2)
      return fail(diags, "E_ARITY", "gather expects 2 inputs");
    int64_t rank = static_cast<int64_t>(in[0].shape.size());
    if (rank < 1) return fail(diags, "E_SHAPE", "gather data rank must >= 1");
    bool ok = false;
    int64_t axis = normalize_axis(attr_get_int(attrs, "axis", 0), rank, ok);
    if (!ok) return fail(diags, "E_ATTR", "gather axis out of range");
    std::vector<int64_t> shape;
    for (int64_t d = 0; d < axis; ++d)
      shape.push_back(in[0].shape[static_cast<size_t>(d)]);
    for (int64_t d : in[1].shape) shape.push_back(d);
    for (size_t d = static_cast<size_t>(axis) + 1; d < in[0].shape.size(); ++d)
      shape.push_back(in[0].shape[d]);
    outputs.push_back(TensorType(in[0].dtype, shape, in[0].device));
    return true;
  }

  if (op == "reduce_sum" || op == "reduce_mean" || op == "reduce_max") {
    if (in.size() != 1) return fail(diags, "E_ARITY", op + " expects 1 input");
    int64_t rank = static_cast<int64_t>(in[0].shape.size());
    std::vector<int64_t> axes;
    if (attr_has(attrs, "axes")) {
      if (!attr_is_ints(attrs, "axes"))
        return fail(diags, "E_ATTR", op + " axes must be ints");
      axes = attr_get_ints(attrs, "axes");
    } else {
      for (int64_t i = 0; i < rank; ++i) axes.push_back(i);
    }
    bool keep = attr_get_bool(attrs, "keepdims", false);
    std::set<int64_t> aset;
    for (int64_t a : axes) {
      bool ok = false;
      int64_t na = normalize_axis(a, rank, ok);
      if (!ok) return fail(diags, "E_ATTR", op + " axis out of range");
      aset.insert(na);
    }
    std::vector<int64_t> shape;
    for (int64_t d = 0; d < rank; ++d) {
      bool reduced = aset.count(d) != 0;
      if (reduced) {
        if (keep) shape.push_back(1);
      } else {
        shape.push_back(in[0].shape[static_cast<size_t>(d)]);
      }
    }
    outputs.push_back(TensorType(in[0].dtype, shape, in[0].device));
    return true;
  }

  if (op == "argmax") {
    if (in.size() != 1) return fail(diags, "E_ARITY", "argmax expects 1 input");
    int64_t rank = static_cast<int64_t>(in[0].shape.size());
    if (rank < 1) return fail(diags, "E_SHAPE", "argmax rank must >= 1");
    bool ok = false;
    int64_t axis = normalize_axis(attr_get_int(attrs, "axis", -1), rank, ok);
    if (!ok) return fail(diags, "E_ATTR", "argmax axis out of range");
    bool keep = attr_get_bool(attrs, "keepdims", false);
    std::vector<int64_t> shape;
    for (int64_t d = 0; d < rank; ++d) {
      if (d == axis) {
        if (keep) shape.push_back(1);
      } else {
        shape.push_back(in[0].shape[static_cast<size_t>(d)]);
      }
    }
    outputs.push_back(TensorType(DType::I64, shape, in[0].device));
    return true;
  }

  if (op == "where") {
    if (in.size() != 3)
      return fail(diags, "E_ARITY", "where expects 3 inputs");
    std::vector<int64_t> s;
    if (!broadcast_shapes(in[0].shape, in[1].shape, s) ||
        !broadcast_shapes(s, in[2].shape, s)) {
      return fail(diags, "E_SHAPE", "where inputs are not broadcastable");
    }
    outputs.push_back(TensorType(promote_dtype(in[1].dtype, in[2].dtype), s,
                                 in[1].device));
    return true;
  }

  if (op == "pad") {
    if (in.size() != 1) return fail(diags, "E_ARITY", "pad expects 1 input");
    int64_t rank = static_cast<int64_t>(in[0].shape.size());
    if (!attr_is_ints(attrs, "pads"))
      return fail(diags, "E_ATTR", "pad requires pads int list");
    auto pads = attr_get_ints(attrs, "pads");
    if (static_cast<int64_t>(pads.size()) != 2 * rank)
      return fail(diags, "E_ATTR", "pad pads length must be 2*rank");
    std::vector<int64_t> shape = in[0].shape;
    for (int64_t d = 0; d < rank; ++d) {
      int64_t p0 = pads[static_cast<size_t>(2 * d)];
      int64_t p1 = pads[static_cast<size_t>(2 * d + 1)];
      if (p0 < 0 || p1 < 0)
        return fail(diags, "E_ATTR", "pad values must be non-negative");
      if (shape[static_cast<size_t>(d)] >= 0)
        shape[static_cast<size_t>(d)] += p0 + p1;
    }
    outputs.push_back(TensorType(in[0].dtype, shape, in[0].device));
    return true;
  }

  if (op == "unsqueeze") {
    if (in.size() != 1)
      return fail(diags, "E_ARITY", "unsqueeze expects 1 input");
    std::vector<int64_t> axes;
    if (attr_has(attrs, "axes")) {
      if (!attr_is_ints(attrs, "axes"))
        return fail(diags, "E_ATTR", "unsqueeze axes must be ints");
      axes = attr_get_ints(attrs, "axes");
    } else {
      axes.push_back(attr_get_int(attrs, "axis", 0));
    }
    int64_t out_rank = static_cast<int64_t>(in[0].shape.size() + axes.size());
    std::set<int64_t> insert;
    for (int64_t a : axes) {
      bool ok = false;
      int64_t na = normalize_axis(a, out_rank, ok);
      if (!ok || insert.count(na))
        return fail(diags, "E_ATTR", "unsqueeze axis invalid or duplicated");
      insert.insert(na);
    }
    std::vector<int64_t> shape;
    size_t src = 0;
    for (int64_t d = 0; d < out_rank; ++d) {
      if (insert.count(d)) {
        shape.push_back(1);
      } else {
        shape.push_back(in[0].shape[src++]);
      }
    }
    outputs.push_back(TensorType(in[0].dtype, shape, in[0].device));
    return true;
  }

  if (op == "squeeze") {
    if (in.size() != 1) return fail(diags, "E_ARITY", "squeeze expects 1 input");
    int64_t rank = static_cast<int64_t>(in[0].shape.size());
    std::set<int64_t> remove;
    if (attr_has(attrs, "axes") || attr_has(attrs, "axis")) {
      std::vector<int64_t> axes;
      if (attr_has(attrs, "axes")) {
        if (!attr_is_ints(attrs, "axes"))
          return fail(diags, "E_ATTR", "squeeze axes must be ints");
        axes = attr_get_ints(attrs, "axes");
      } else {
        axes.push_back(attr_get_int(attrs, "axis", 0));
      }
      for (int64_t a : axes) {
        bool ok = false;
        int64_t na = normalize_axis(a, rank, ok);
        if (!ok) return fail(diags, "E_ATTR", "squeeze axis out of range");
        int64_t dim = in[0].shape[static_cast<size_t>(na)];
        if (dim >= 0 && dim != 1)
          return fail(diags, "E_SHAPE", "squeeze axis dim is not 1");
        remove.insert(na);
      }
    } else {
      for (int64_t d = 0; d < rank; ++d) {
        if (in[0].shape[static_cast<size_t>(d)] == 1) remove.insert(d);
      }
    }
    std::vector<int64_t> shape;
    for (int64_t d = 0; d < rank; ++d) {
      if (!remove.count(d)) shape.push_back(in[0].shape[static_cast<size_t>(d)]);
    }
    outputs.push_back(TensorType(in[0].dtype, shape, in[0].device));
    return true;
  }

  if (op == "flatten") {
    if (in.size() != 1) return fail(diags, "E_ARITY", "flatten expects 1 input");
    int64_t rank = static_cast<int64_t>(in[0].shape.size());
    if (rank < 1) return fail(diags, "E_SHAPE", "flatten rank must >= 1");
    bool ok1 = false, ok2 = false;
    int64_t start = normalize_axis(attr_get_int(attrs, "start_dim", 0), rank,
                                   ok1);
    int64_t end = normalize_axis(attr_get_int(attrs, "end_dim", -1), rank, ok2);
    if (!ok1 || !ok2 || start > end)
      return fail(diags, "E_ATTR", "flatten dims out of range");
    std::vector<int64_t> shape;
    for (int64_t d = 0; d < start; ++d)
      shape.push_back(in[0].shape[static_cast<size_t>(d)]);
    int64_t prod = 1;
    bool dyn = false;
    for (int64_t d = start; d <= end; ++d) {
      int64_t dim = in[0].shape[static_cast<size_t>(d)];
      if (dim < 0) {
        dyn = true;
      } else if (prod >= 0 && dim != 0 &&
                 prod > std::numeric_limits<int64_t>::max() / dim) {
        dyn = true;
      } else if (!dyn) {
        prod *= dim;
      }
    }
    shape.push_back(dyn ? -1 : prod);
    for (int64_t d = end + 1; d < rank; ++d)
      shape.push_back(in[0].shape[static_cast<size_t>(d)]);
    outputs.push_back(TensorType(in[0].dtype, shape, in[0].device));
    return true;
  }

  if (op == "rope") {
    if (in.empty() || in.size() > 2)
      return fail(diags, "E_ARITY", "rope expects 1 or 2 inputs");
    outputs.push_back(in[0]);
    return true;
  }

  if (op == "attention" || op == "scaled_dot_product_attention") {
    if (in.size() < 3 || in.size() > 4)
      return fail(diags, "E_ARITY", op + " expects 3 or 4 inputs");
    if (in[0].shape.size() < 2)
      return fail(diags, "E_SHAPE", op + " query rank must be >= 2");
    outputs.push_back(in[0]);
    return true;
  }

  return fail(diags, "E_OP", "inference not implemented for op '" + op + "'");
}

bool infer_node_types(const IRNode& node, const std::vector<TensorType>& inputs,
                      std::vector<TensorType>& outputs,
                      std::vector<Diagnostic>& diags,
                      size_t declared_outputs) {
  size_t nout = declared_outputs ? declared_outputs : node.outputs.size();
  std::vector<Diagnostic> local;
  size_t before = outputs.size();
  outputs.clear();
  bool ok = infer_op_types(node.op, inputs, node.attrs, nout, outputs, local);
  for (auto& d : local) {
    if (d.severity == Diagnostic::Severity::Error && d.node == kInvalidNode)
      d.node = node.id;
    if (!d.loc.valid()) d.loc = node.loc;
    diags.push_back(std::move(d));
  }
  (void)before;
  return ok;
}

bool infer_output_types(const IRNode& node, const std::vector<TensorType>& inputs,
                        std::vector<TensorType>& outputs,
                        std::vector<Diagnostic>& diags) {
  return infer_node_types(node, inputs, outputs, diags, node.outputs.size());
}

// ---------------------------------------------------------------------------
// Bridge adapter + lowering
// ---------------------------------------------------------------------------
LoweringInput adapt_bridge(const ModuleBridge& bridge) {
  LoweringInput in;
  if (bridge.module_name) in.module_name = bridge.module_name();
  if (bridge.tensors) in.tensors = bridge.tensors();
  if (bridge.ops) in.ops = bridge.ops();
  if (bridge.nodes) in.nodes = bridge.nodes();
  if (bridge.edges) in.edges = bridge.edges();
  if (bridge.inputs) in.inputs = bridge.inputs();
  if (bridge.outputs) in.outputs = bridge.outputs();
  if (bridge.metadata) in.metadata = bridge.metadata();
  return in;
}

namespace {

size_t natural_outputs(const std::string& op, const AttrMap& attrs) {
  if (op == "split") {
    if (attr_is_ints(attrs, "sizes"))
      return attr_get_ints(attrs, "sizes").size();
    if (attr_is_ints(attrs, "split"))
      return attr_get_ints(attrs, "split").size();
    int64_t n = attr_get_int(attrs, "num_outputs", 0);
    if (n > 0) return static_cast<size_t>(n);
  }
  return 1;
}

void expand_nodes_and_edges(const LoweringInput& input, LoweringInput& work,
                            std::vector<Diagnostic>& diags) {
  work.tensors = input.tensors;
  work.inputs = input.inputs;
  work.outputs = input.outputs;
  work.metadata = input.metadata;
  work.module_name = input.module_name;
  work.ops = input.ops;
  work.edges = input.edges;

  if (work.ops.empty() && !input.nodes.empty()) {
    std::map<std::string, std::vector<std::string>> node_outputs;
    std::map<std::string, std::string> node_name_by_name;
    std::vector<std::string> known_value_names;
    for (const auto& t : input.tensors) known_value_names.push_back(t.name);
    for (const auto& nd : input.nodes) {
      std::string base = nd.name.empty() ? ("node_" + nd.op) : nd.name;
      std::vector<std::string> outs = nd.output_names;
      if (outs.empty()) {
        size_t cnt = natural_outputs(nd.op, nd.attrs);
        for (size_t i = 0; i < cnt; ++i) {
          if (cnt == 1) {
            outs.push_back(base);
          } else {
            outs.push_back(base + ".out" + std::to_string(i));
          }
        }
      }
      node_outputs[base] = outs;
      node_name_by_name[base] = base;
      for (const auto& o : outs) known_value_names.push_back(o);
    }
    std::set<std::string> known_set(known_value_names.begin(),
                                    known_value_names.end());
    std::map<std::string, std::vector<const EdgeDecl*>> incoming;
    for (const auto& e : input.edges) {
      if (!node_name_by_name.count(e.dst)) {
        diags.push_back(make_diag(Diagnostic::Severity::Warning, "W_EDGE",
                                  "edge targets unknown node '" + e.dst + "'"));
        continue;
      }
      incoming[e.dst].push_back(&e);
    }
    for (const auto& nd : input.nodes) {
      std::string base = nd.name.empty() ? ("node_" + nd.op) : nd.name;
      OpDecl op;
      op.op = nd.op;
      op.attrs = nd.attrs;
      op.name = base;
      op.loc = nd.loc;
      auto& outs = node_outputs[base];
      op.outputs = outs;
      auto it = incoming.find(base);
      if (it != incoming.end()) {
        for (const EdgeDecl* e : it->second) {
          std::string src = e->src;
          if (!known_set.count(src)) {
            auto no = node_outputs.find(src);
            if (no != node_outputs.end()) {
              if (e->output_slot >= 0 &&
                  static_cast<size_t>(e->output_slot) < no->second.size()) {
                src = no->second[static_cast<size_t>(e->output_slot)];
              } else if (!no->second.empty()) {
                src = no->second[0];
              }
            }
          }
          if (e->input_slot >= 0) {
            if (op.inputs.size() <= static_cast<size_t>(e->input_slot))
              op.inputs.resize(static_cast<size_t>(e->input_slot) + 1);
            if (!op.inputs[static_cast<size_t>(e->input_slot)].empty()) {
              diags.push_back(make_diag(
                  Diagnostic::Severity::Error, "E_EDGE",
                  "multiple edges target node '" + base + "' input slot " +
                      std::to_string(e->input_slot)));
            }
            op.inputs[static_cast<size_t>(e->input_slot)] = src;
          } else {
            op.inputs.push_back(src);
          }
        }
        for (const auto& slot : op.inputs) {
          if (slot.empty()) {
            diags.push_back(make_diag(
                Diagnostic::Severity::Error, "E_EDGE",
                "node '" + base + "' has an empty edge input slot"));
          }
        }
      }
      work.ops.push_back(std::move(op));
    }
  } else if (!input.edges.empty()) {
    // Attach edges to ops that did not declare inputs explicitly.
    std::map<std::string, std::vector<const EdgeDecl*>> incoming;
    for (const auto& e : input.edges) incoming[e.dst].push_back(&e);
    for (auto& op : work.ops) {
      auto it = incoming.find(op.name);
      if (it == incoming.end()) continue;
      if (!op.inputs.empty()) continue;
      for (const EdgeDecl* e : it->second) {
        if (e->input_slot >= 0) {
          if (op.inputs.size() <= static_cast<size_t>(e->input_slot))
            op.inputs.resize(static_cast<size_t>(e->input_slot) + 1);
          op.inputs[static_cast<size_t>(e->input_slot)] = e->src;
        } else {
          op.inputs.push_back(e->src);
        }
      }
    }
  }
}

}  // namespace

LoweringResult lower_module(const LoweringInput& input,
                            const LoweringOptions& options) {
  LoweringResult result;
  IRGraph& g = result.graph;
  std::vector<Diagnostic>& diags = result.diagnostics;

  LoweringInput work;
  expand_nodes_and_edges(input, work, diags);

  for (const auto& kv : work.metadata)
    g.metadata[kv.first] = kv.second;
  if (!work.module_name.empty()) g.metadata["module.name"] = work.module_name;
  g.metadata["ir.version"] = "1";

  std::map<std::string, ValueId> name_to_value;
  std::vector<ValueId> implicit_inputs;
  std::vector<ValueId> explicit_input_ops;
  std::vector<ValueId> explicit_output_ops;

  // 1. Declared tensors (parameters / constants / named placeholders).
  for (const auto& t : work.tensors) {
    if (t.name.empty()) {
      diags.push_back(make_diag(Diagnostic::Severity::Error, "E_TENSOR_NAME",
                                "tensor declaration has empty name"));
      continue;
    }
    if (name_to_value.count(t.name)) {
      diags.push_back(make_diag(Diagnostic::Severity::Error, "E_TENSOR_DUP",
                                "duplicate tensor declaration '" + t.name +
                                    "'"));
      continue;
    }
    TensorType ty = t.type;
    if (ty.device.empty()) ty.device = "cpu";
    IRValue val;
    val.type = ty;
    val.name = t.name;
    val.loc = t.loc;
    val.attrs = t.attrs;
    if (t.is_parameter) val.attrs["parameter"] = attr_bool(true);
    if (t.has_initial_data) {
      if (!ty.is_fully_static()) {
        diags.push_back(make_diag(
            Diagnostic::Severity::Error, "E_CONST_SHAPE",
            "initial tensor '" + t.name + "' must have static dtype and shape"));
      } else {
        uint64_t expect = ty.byte_size();
        if (expect != static_cast<uint64_t>(t.initial_data.size())) {
          std::ostringstream ss;
          ss << "initial data for '" << t.name << "' has "
             << t.initial_data.size() << " bytes, expected " << expect;
          diags.push_back(make_diag(Diagnostic::Severity::Error,
                                    "E_CONST_BYTES", ss.str()));
        }
      }
      uint64_t cid =
          options.intern_constants
              ? g.constants.intern(ty, t.initial_data, t.name,
                                   options.constant_alignment)
              : g.constants.add(ty, t.initial_data, t.name,
                                options.constant_alignment);
      val.is_constant = true;
      val.constant_id = cid;
    }
    ValueId id = g.add_value(ty, t.name);
    g.values[id].is_constant = val.is_constant;
    g.values[id].constant_id = val.constant_id;
    g.values[id].attrs = std::move(val.attrs);
    g.values[id].loc = std::move(val.loc);
    name_to_value[t.name] = id;
  }

  auto get_or_create_value = [&](const std::string& name, bool& created) {
    created = false;
    auto it = name_to_value.find(name);
    if (it != name_to_value.end()) return it->second;
    // Undeclared values default to a dynamic rank-2 f32 activation so shape
    // inference can proceed; explicit TensorDecl entries should be preferred.
    TensorType ty;
    ty.dtype = DType::F32;
    ty.shape = {-1, -1};
    ty.device = "cpu";
    ValueId id = g.add_value(ty, name);
    name_to_value[name] = id;
    created = true;
    return id;
  };

  // 2. Lower ops/nodes.
  for (size_t oi = 0; oi < work.ops.size(); ++oi) {
    const OpDecl& od = work.ops[oi];
    std::string node_name = od.name.empty()
                                ? ("op_" + std::to_string(oi) + "_" + od.op)
                                : od.name;

    if (od.op == "input") {
      if (!od.inputs.empty()) {
        diags.push_back(make_diag(Diagnostic::Severity::Error, "E_INPUT_OP",
                                  "input op '" + node_name + "' takes no inputs"));
      }
      if (od.outputs.empty()) {
        diags.push_back(make_diag(Diagnostic::Severity::Error, "E_INPUT_OP",
                                  "input op '" + node_name + "' needs output"));
        continue;
      }
      for (const auto& oname : od.outputs) {
        bool created = false;
        ValueId id = get_or_create_value(oname, created);
        IRValue& v = g.values[id];
        if (created || v.type.dtype == DType::UNKNOWN) {
          DType dt = DType::F32;
          if (attr_has(od.attrs, "dtype")) {
            dt = dtype_from_string(attr_get_string(od.attrs, "dtype", "f32"));
            if (dt == DType::UNKNOWN) {
              diags.push_back(make_diag(Diagnostic::Severity::Error, "E_ATTR",
                                        "input op has unknown dtype"));
              dt = DType::F32;
            }
          }
          v.type.dtype = dt;
          v.type.shape = attr_get_ints(od.attrs, "shape", {});
          v.type.device = attr_get_string(od.attrs, "device", "cpu");
        }
        v.attrs = od.attrs;
        if (!v.loc.valid()) v.loc = od.loc;
        explicit_input_ops.push_back(id);
      }
      continue;
    }
    if (od.op == "output") {
      for (const auto& iname : od.inputs) {
        auto it = name_to_value.find(iname);
        if (it == name_to_value.end()) {
          bool created = false;
          ValueId id = get_or_create_value(iname, created);
          if (created) implicit_inputs.push_back(id);
          diags.push_back(make_diag(
              Diagnostic::Severity::Warning, "W_IMPLICIT_INPUT",
              "output op '" + node_name + "' references undefined value '" +
                  iname + "'"));
          explicit_output_ops.push_back(id);
        } else {
          explicit_output_ops.push_back(it->second);
        }
      }
      continue;
    }

    IRNode node;
    node.op = od.op;
    node.attrs = od.attrs;
    node.name = node_name;
    node.loc = od.loc;
    node.flags = is_pure_op(od.op) ? kNodePure : kNodeNone;

    // Resolve inputs.
    for (const auto& iname : od.inputs) {
      bool created = false;
      ValueId id = get_or_create_value(iname, created);
      if (created) {
        implicit_inputs.push_back(id);
        if (!options.allow_implicit_inputs) {
          diags.push_back(make_diag(Diagnostic::Severity::Error,
                                    "E_INPUT_MISSING",
                                    "undefined input '" + iname + "' in " +
                                        node_name));
        } else {
          diags.push_back(make_diag(
              Diagnostic::Severity::Warning, "W_IMPLICIT_INPUT",
              "implicit input '" + iname + "' created for " + node_name));
        }
      }
      node.inputs.push_back(id);
    }

    // Resolve outputs.
    std::vector<std::string> out_names = od.outputs;
    if (out_names.empty()) {
      size_t cnt = natural_outputs(od.op, od.attrs);
      std::string base = node_name;
      for (size_t i = 0; i < cnt; ++i) {
        out_names.push_back(cnt == 1 ? base : base + ".out" + std::to_string(i));
      }
    }
    for (const auto& oname : out_names) {
      auto it = name_to_value.find(oname);
      ValueId id = kInvalidValue;
      if (it != name_to_value.end()) {
        const IRValue& v = g.values[it->second];
        if (!v.is_constant && v.producer == kInvalidNode) {
          id = it->second;  // reuse declared placeholder
        } else {
          diags.push_back(make_diag(
              Diagnostic::Severity::Error, "E_VALUE_REDEF",
              "value '" + oname + "' is defined more than once (" +
                  node_name + ")"));
          TensorType unset;
          unset.dtype = DType::UNKNOWN;
          unset.shape.clear();
          unset.device = "cpu";
          id = g.add_value(unset, oname + "#" + std::to_string(oi));
          name_to_value[oname + "#" + std::to_string(oi)] = id;
        }
      } else {
        TensorType unset;
        unset.dtype = DType::UNKNOWN;
        unset.shape.clear();
        unset.device = "cpu";
        id = g.add_value(unset, oname);
        name_to_value[oname] = id;
      }
      node.outputs.push_back(id);
    }

    std::vector<TensorType> input_types;
    input_types.reserve(node.inputs.size());
    for (ValueId in : node.inputs) input_types.push_back(g.values[in].type);

    bool inferred_ok = false;
    std::vector<TensorType> out_types;
    if (options.infer_shapes) {
      size_t before = diags.size();
      inferred_ok = infer_node_types(node, input_types, out_types, diags,
                                     node.outputs.size());
      for (size_t d = before; d < diags.size(); ++d) {
        if (diags[d].node == kInvalidNode)
          diags[d].node = static_cast<NodeId>(g.nodes.size());
        if (!diags[d].loc.valid()) diags[d].loc = node.loc;
      }
      if (inferred_ok && out_types.size() != node.outputs.size()) {
        diags.push_back(make_diag(
            Diagnostic::Severity::Error, "E_ARITY",
            "op '" + od.op + "' inferred " + std::to_string(out_types.size()) +
                " outputs but node declares " +
                std::to_string(node.outputs.size())));
        inferred_ok = false;
      }
    }

    for (size_t i = 0; i < node.outputs.size(); ++i) {
      ValueId out_id = node.outputs[i];
      IRValue& v = g.values[out_id];
      if (v.loc.file.empty() && v.loc.line == 0) v.loc = od.loc;
      if (!options.infer_shapes || !inferred_ok || i >= out_types.size()) {
        if (v.type.dtype == DType::UNKNOWN) {
          // Preserve explicit declared type; otherwise leave unknown so
          // verification flags the unresolved type.
          v.type.device = v.type.device.empty() ? "cpu" : v.type.device;
        }
        continue;
      }
      const TensorType& t = out_types[i];
      if (v.type.dtype == DType::UNKNOWN) {
        v.type = t;
      } else {
        TensorType merged;
        if (!types_compatible(v.type, t)) {
          std::ostringstream ss;
          ss << "declared output type " << v.type.str()
             << " conflicts with inferred type " << t.str() << " for op '"
             << od.op << "'";
          diags.push_back(make_diag(Diagnostic::Severity::Error,
                                    "E_TYPE_MISMATCH", ss.str()));
        } else if (merge_types(v.type, t, merged)) {
          v.type = merged;
        }
      }
    }

    NodeId nid = g.add_node(node.op, node.inputs, node.outputs, node.attrs,
                            node.name, node.loc, node.flags);
    (void)nid;
  }

  // 3. Graph inputs contract.
  std::vector<ValueId> gin;
  auto push_input = [&](ValueId id) {
    if (id >= g.values.size()) {
      diags.push_back(make_diag(Diagnostic::Severity::Error, "E_INPUT_REF",
                                "graph input references missing value"));
      return;
    }
    if (std::find(gin.begin(), gin.end(), id) == gin.end()) gin.push_back(id);
  };
  if (!work.inputs.empty()) {
    for (const auto& name : work.inputs) {
      auto it = name_to_value.find(name);
      if (it == name_to_value.end()) {
        diags.push_back(make_diag(Diagnostic::Severity::Error, "E_INPUT_REF",
                                  "graph input '" + name + "' not found"));
        continue;
      }
      push_input(it->second);
    }
    for (ValueId id : implicit_inputs) push_input(id);
  } else if (!explicit_input_ops.empty()) {
    for (ValueId id : explicit_input_ops) push_input(id);
    for (ValueId id : implicit_inputs) push_input(id);
  } else {
    for (const auto& v : g.values) {
      if (!v.is_constant && v.producer == kInvalidNode) push_input(v.id);
    }
  }
  // Contract: every undefined, non-constant value used by the graph must be a
  // declared graph input.
  for (const auto& v : g.values) {
    if (!v.is_constant && v.producer == kInvalidNode) push_input(v.id);
  }
  g.inputs = gin;

  // 4. Graph outputs contract.
  std::vector<ValueId> gout;
  auto push_output = [&](ValueId id) {
    if (id >= g.values.size()) {
      diags.push_back(make_diag(Diagnostic::Severity::Error, "E_OUTPUT_REF",
                                "graph output references missing value"));
      return;
    }
    if (std::find(gout.begin(), gout.end(), id) == gout.end())
      gout.push_back(id);
  };
  if (!work.outputs.empty()) {
    for (const auto& name : work.outputs) {
      auto it = name_to_value.find(name);
      if (it == name_to_value.end()) {
        diags.push_back(make_diag(Diagnostic::Severity::Error, "E_OUTPUT_REF",
                                  "graph output '" + name + "' not found"));
        continue;
      }
      push_output(it->second);
    }
  } else if (!explicit_output_ops.empty()) {
    for (ValueId id : explicit_output_ops) push_output(id);
  } else {
    std::vector<uint8_t> used(g.values.size(), 0);
    for (const auto& n : g.nodes) {
      for (ValueId in : n.inputs) {
        if (in < used.size()) used[in] = 1;
      }
    }
    std::vector<uint8_t> is_input(g.values.size(), 0);
    for (ValueId id : g.inputs) {
      if (id < is_input.size()) is_input[id] = 1;
    }
    for (const auto& v : g.values) {
      if (is_input[v.id] || used[v.id]) continue;
      if (v.producer != kInvalidNode || v.is_constant)
        push_output(v.id);
    }
    if (gout.empty() && !g.inputs.empty()) {
      // Degenerate graph: pass through last input.
      gout.push_back(g.inputs.back());
    }
  }
  g.outputs = gout;

  return result;
}

LoweringResult lower_from_bridge(const ModuleBridge& bridge,
                                 const LoweringOptions& options) {
  return lower_module(adapt_bridge(bridge), options);
}

}  // namespace ir
}  // namespace qwan
