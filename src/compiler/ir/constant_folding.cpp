#include "constant_folding.hpp"

#include <algorithm>
#include <cmath>
#include <cstring>
#include <limits>
#include <sstream>

#include "lowering.hpp"

namespace qwan {
namespace ir {

namespace {

bool read_f32(const std::vector<uint8_t>& d, int64_t idx, float& out) {
  size_t off = static_cast<size_t>(idx) * 4;
  if (off + 4 > d.size()) return false;
  std::memcpy(&out, d.data() + off, 4);
  return true;
}

bool read_i64(const std::vector<uint8_t>& d, int64_t idx, int64_t& out) {
  size_t off = static_cast<size_t>(idx) * 8;
  if (off + 8 > d.size()) return false;
  std::memcpy(&out, d.data() + off, 8);
  return true;
}

void write_f32(std::vector<uint8_t>& d, int64_t idx, float v) {
  size_t off = static_cast<size_t>(idx) * 4;
  if (off + 4 > d.size()) d.resize(off + 4);
  std::memcpy(d.data() + off, &v, 4);
}

void write_i64(std::vector<uint8_t>& d, int64_t idx, int64_t v) {
  size_t off = static_cast<size_t>(idx) * 8;
  if (off + 8 > d.size()) d.resize(off + 8);
  std::memcpy(d.data() + off, &v, 8);
}

void write_i64_bits(std::vector<uint8_t>& d, int64_t idx, uint64_t bits) {
  size_t off = static_cast<size_t>(idx) * 8;
  if (off + 8 > d.size()) d.resize(off + 8);
  std::memcpy(d.data() + off, &bits, 8);
}

std::vector<int64_t> decode_index(int64_t lin,
                                  const std::vector<int64_t>& shape) {
  std::vector<int64_t> idx(shape.size(), 0);
  for (size_t i = shape.size(); i > 0; --i) {
    int64_t dim = shape[i - 1];
    if (dim <= 0) {
      idx[i - 1] = 0;
    } else {
      idx[i - 1] = lin % dim;
      lin /= dim;
    }
  }
  return idx;
}

int64_t broadcast_offset(const std::vector<int64_t>& out_idx,
                         const std::vector<int64_t>& in_shape,
                         const std::vector<int64_t>& in_strides) {
  if (in_shape.empty()) return 0;
  size_t off = out_idx.size() - in_shape.size();
  int64_t lin = 0;
  for (size_t i = 0; i < in_shape.size(); ++i) {
    int64_t c = in_shape[i] == 1 ? 0 : out_idx[off + i];
    lin += c * in_strides[i];
  }
  return lin;
}

std::vector<int64_t> make_strides(const std::vector<int64_t>& shape) {
  std::vector<int64_t> strides(shape.size(), 1);
  int64_t acc = 1;
  for (size_t i = shape.size(); i > 0; --i) {
    strides[i - 1] = acc;
    int64_t d = shape[i - 1];
    acc *= d > 0 ? d : 1;
  }
  return strides;
}

struct ConstRef {
  TensorType type;
  const std::vector<uint8_t>* data = nullptr;
};

bool get_const(const IRGraph& g, ValueId id, ConstRef& out) {
  const IRValue* v = g.find_value(id);
  if (!v || !v->is_constant) return false;
  const ConstantEntry* c = g.constants.get(v->constant_id);
  if (!c) return false;
  if (!c->type.is_fully_static()) return false;
  if (c->type.dtype != DType::F32 && c->type.dtype != DType::I64) return false;
  out.type = c->type;
  out.data = &c->data;
  return true;
}

bool within_limit(const TensorType& t, const FoldOptions& opt) {
  int64_t n = t.numel();
  if (n < 0) return false;
  if (static_cast<uint64_t>(n) > static_cast<uint64_t>(opt.max_elements))
    return false;
  if (t.byte_size() > static_cast<uint64_t>(opt.max_bytes)) return false;
  return true;
}

bool same_dtype(const std::vector<ConstRef>& ins, DType& dt) {
  if (ins.empty()) return false;
  dt = ins[0].type.dtype;
  for (const auto& c : ins) {
    if (c.type.dtype != dt) return false;
  }
  return dt == DType::F32 || dt == DType::I64;
}

bool fold_node(const IRGraph& g, const IRNode& node, const FoldOptions& opt,
               TensorType& result_type, std::vector<uint8_t>& result_data) {
  static const char* kSupported[] = {"add",     "sub",       "mul",
                                     "div",     "neg",       "reshape",
                                     "transpose", "permute", "cast"};
  bool supported = false;
  for (const char* s : kSupported) {
    if (node.op == s) {
      supported = true;
      break;
    }
  }
  if (!supported) return false;
  if (node.outputs.size() != 1 || node.inputs.empty()) return false;
  if (!is_pure_op(node.op)) return false;

  std::vector<ConstRef> ins;
  for (ValueId in : node.inputs) {
    ConstRef c;
    if (!get_const(g, in, c)) return false;
    if (!within_limit(c.type, opt)) return false;
    ins.push_back(c);
  }

  std::vector<TensorType> in_types;
  for (const auto& c : ins) in_types.push_back(c.type);
  std::vector<TensorType> inferred;
  std::vector<Diagnostic> diags;
  if (!infer_op_types(node.op, in_types, node.attrs, 1, inferred, diags))
    return false;
  if (inferred.size() != 1) return false;
  result_type = inferred[0];
  if (!result_type.is_fully_static() || !within_limit(result_type, opt))
    return false;
  if (result_type.dtype != DType::F32 && result_type.dtype != DType::I64)
    return false;

  const int64_t n = result_type.numel();
  const size_t es = dtype_size(result_type.dtype);
  result_data.assign(static_cast<size_t>(n) * es, 0);

  if (node.op == "add" || node.op == "sub" || node.op == "mul" ||
      node.op == "div") {
    if (ins.size() != 2) return false;
    DType dt = DType::UNKNOWN;
    if (!same_dtype(ins, dt)) return false;
    if (dt != result_type.dtype) return false;
    const auto& sa = ins[0].type.shape;
    const auto& sb = ins[1].type.shape;
    std::vector<int64_t> bs;
    if (!broadcast_shapes(sa, sb, bs)) return false;
    if (bs != result_type.shape) return false;
    auto stra = make_strides(sa);
    auto strb = make_strides(sb);
    std::vector<int64_t> out_idx;
    if (dt == DType::F32) {
      float a = 0.0f, b = 0.0f;
      for (int64_t lin = 0; lin < n; ++lin) {
        out_idx = decode_index(lin, bs);
        int64_t ia = broadcast_offset(out_idx, sa, stra);
        int64_t ib = broadcast_offset(out_idx, sb, strb);
        if (!read_f32(*ins[0].data, ia, a) ||
            !read_f32(*ins[1].data, ib, b))
          return false;
        float r = 0.0f;
        if (node.op == "add") r = a + b;
        else if (node.op == "sub") r = a - b;
        else if (node.op == "mul") r = a * b;
        else {
          if (b == 0.0f) return false;
          r = a / b;
        }
        write_f32(result_data, lin, r);
      }
    } else {
      int64_t ai = 0, bi = 0;
      for (int64_t lin = 0; lin < n; ++lin) {
        out_idx = decode_index(lin, bs);
        int64_t ia = broadcast_offset(out_idx, sa, stra);
        int64_t ib = broadcast_offset(out_idx, sb, strb);
        if (!read_i64(*ins[0].data, ia, ai) ||
            !read_i64(*ins[1].data, ib, bi))
          return false;
        uint64_t ua = static_cast<uint64_t>(ai);
        uint64_t ub = static_cast<uint64_t>(bi);
        if (node.op == "add") {
          write_i64_bits(result_data, lin, ua + ub);
        } else if (node.op == "sub") {
          write_i64_bits(result_data, lin, ua - ub);
        } else if (node.op == "mul") {
          write_i64_bits(result_data, lin, ua * ub);
        } else {
          if (bi == 0) return false;
          if (ai == std::numeric_limits<int64_t>::min() && bi == -1)
            return false;
          write_i64(result_data, lin, ai / bi);
        }
      }
    }
    return true;
  }

  if (node.op == "neg") {
    if (ins.size() != 1) return false;
    DType dt = DType::UNKNOWN;
    if (!same_dtype(ins, dt)) return false;
    if (dt != result_type.dtype) return false;
    if (ins[0].type.shape != result_type.shape) return false;
    if (dt == DType::F32) {
      float a = 0.0f;
      for (int64_t i = 0; i < n; ++i) {
        if (!read_f32(*ins[0].data, i, a)) return false;
        write_f32(result_data, i, -a);
      }
    } else {
      int64_t a = 0;
      for (int64_t i = 0; i < n; ++i) {
        if (!read_i64(*ins[0].data, i, a)) return false;
        write_i64_bits(result_data, i, uint64_t(0) - static_cast<uint64_t>(a));
      }
    }
    return true;
  }

  if (node.op == "reshape") {
    if (ins.size() != 1) return false;
    if (ins[0].type.dtype != result_type.dtype) return false;
    if (ins[0].type.numel() != result_type.numel()) return false;
    result_data = *ins[0].data;
    if (result_data.size() != static_cast<size_t>(n) * es)
      result_data.resize(static_cast<size_t>(n) * es, 0);
    return true;
  }

  if (node.op == "transpose" || node.op == "permute") {
    if (ins.size() != 1) return false;
    if (ins[0].type.dtype != result_type.dtype) return false;
    const auto& in_shape = ins[0].type.shape;
    int64_t rank = static_cast<int64_t>(in_shape.size());
    std::vector<int64_t> perm;
    if (attr_has(node.attrs, "perm")) {
      perm = attr_get_ints(node.attrs, "perm");
    } else {
      for (int64_t i = rank - 1; i >= 0; --i) perm.push_back(i);
    }
    if (static_cast<int64_t>(perm.size()) != rank) return false;
    for (int64_t& p : perm) {
      if (p < 0) p += rank;
      if (p < 0 || p >= rank) return false;
    }
    auto in_strides = make_strides(in_shape);
    std::vector<int64_t> out_idx;
    for (int64_t lin = 0; lin < n; ++lin) {
      out_idx = decode_index(lin, result_type.shape);
      int64_t in_lin = 0;
      for (int64_t d = 0; d < rank; ++d) {
        in_lin += out_idx[static_cast<size_t>(d)] *
                  in_strides[static_cast<size_t>(perm[static_cast<size_t>(d)])];
      }
      size_t src = static_cast<size_t>(in_lin) * es;
      size_t dst = static_cast<size_t>(lin) * es;
      if (src + es > ins[0].data->size()) return false;
      std::memcpy(result_data.data() + dst, ins[0].data->data() + src, es);
    }
    return true;
  }

  if (node.op == "cast") {
    if (ins.size() != 1) return false;
    DType src = ins[0].type.dtype;
    DType dst = result_type.dtype;
    if (ins[0].type.shape != result_type.shape) return false;
    if (src != DType::F32 && src != DType::I64) return false;
    if (dst != DType::F32 && dst != DType::I64) return false;
    if (src == dst) {
      result_data = *ins[0].data;
      if (result_data.size() != static_cast<size_t>(n) * es)
        result_data.resize(static_cast<size_t>(n) * es, 0);
      return true;
    }
    if (src == DType::I64 && dst == DType::F32) {
      int64_t a = 0;
      for (int64_t i = 0; i < n; ++i) {
        if (!read_i64(*ins[0].data, i, a)) return false;
        write_f32(result_data, i, static_cast<float>(a));
      }
      return true;
    }
    if (src == DType::F32 && dst == DType::I64) {
      const double limit = 9223372036854775808.0;  // 2^63
      float a = 0.0f;
      for (int64_t i = 0; i < n; ++i) {
        if (!read_f32(*ins[0].data, i, a)) return false;
        if (!std::isfinite(a)) return false;
        double v = static_cast<double>(a);
        if (v >= limit || v < -limit) return false;
        write_i64(result_data, i, static_cast<int64_t>(a));
      }
      return true;
    }
    return false;
  }

  return false;
}

}  // namespace

FoldStats fold_constants(IRGraph& graph, const FoldOptions& options) {
  FoldStats stats;
  while (true) {
    std::vector<NodeId> order;
    std::string err;
    if (!graph.toposort(order, &err)) {
      Diagnostic d;
      d.severity = Diagnostic::Severity::Error;
      d.code = "E_CYCLE";
      d.message = err;
      stats.diagnostics.push_back(d);
      break;
    }
    bool folded_any = false;
    for (NodeId nid : order) {
      const IRNode* node = graph.find_node(nid);
      if (!node) continue;
      TensorType result_type;
      std::vector<uint8_t> result_data;
      if (!fold_node(graph, *node, options, result_type, result_data)) {
        continue;
      }
      ValueId out_id = node->outputs[0];
      std::string out_name;
      if (out_id < graph.values.size()) out_name = graph.values[out_id].name;
      std::string node_name = node->name;
      std::string node_op = node->op;
      size_t before = graph.constants.size();
      uint64_t cid = graph.constants.intern(result_type, result_data, out_name,
                                           64);
      if (graph.constants.size() > before) stats.created_constants++;
      if (out_id < graph.values.size()) {
        IRValue& v = graph.values[out_id];
        v.type = result_type;
        v.is_constant = true;
        v.constant_id = cid;
        v.producer = kInvalidNode;
        v.attrs["folded"] = attr_bool(true);
      }
      graph.remove_nodes({nid});
      stats.folded_nodes++;
      stats.diagnostics.push_back(
          Diagnostic{Diagnostic::Severity::Info, "I_FOLDED",
                     "folded node '" + node_name + "' (" + node_op + ")",
                     kInvalidNode, out_id, SourceLoc()});
      folded_any = true;
      break;
    }
    if (!folded_any) break;
  }
  return stats;
}

}  // namespace ir
}  // namespace qwan
