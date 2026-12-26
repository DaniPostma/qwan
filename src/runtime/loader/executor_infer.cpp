#include "executor_internal.hpp"

namespace qwan {
namespace runtime {

namespace exec_impl {

namespace {

static bool require_inputs(const std::vector<const Tensor*>& in, size_t count,
                           std::string& err, const GraphNode& node) {
    if (in.size() < count) {
        err = "node " + std::to_string(node.id) + " op '" + node.op + "' expects at least " +
              std::to_string(count) + " inputs";
        return false;
    }
    for (size_t i = 0; i < count; ++i) {
        if (!in[i]) {
            err = "node " + std::to_string(node.id) + " has null input " + std::to_string(i);
            return false;
        }
        if (in[i]->dtype == DType::Unknown) {
            err = "node " + std::to_string(node.id) + " input " + std::to_string(i) +
                  " has unknown dtype/shape";
            return false;
        }
    }
    return true;
}

static bool is_scalar_binary(const std::string& op) {
    return op == "add_scalar" || op == "sub_scalar" || op == "mul_scalar" ||
           op == "div_scalar";
}

static bool is_unary_op(const std::string& op) {
    static const char* names[] = {
        "relu", "gelu", "silu", "sigmoid", "tanh", "exp", "log", "sqrt", "abs",
        "leaky_relu", "elu", "softplus", "clip", "activation", "identity",
        "neg", "square",
    };
    for (const char* n : names) {
        if (op == n) return true;
    }
    return false;
}

} // namespace

bool infer_op(const GraphNode& node, const std::vector<const Tensor*>& in,
              std::vector<OutputSpec>& specs, std::string& error) {
    specs.clear();
    std::string op = canonical_op(node.op);
    OutputSpec spec;

    auto fail = [&](const std::string& msg) {
        error = "node " + std::to_string(node.id) + " op '" + node.op + "': " + msg;
        return false;
    };

    if (op == "embedding") {
        if (!require_inputs(in, 2, error, node)) return false;
        int wi = 0, ii = 1;
        std::string order;
        if (attr_string(node, {"embedding_order"}, order)) {
            if (order == "indices_first") { wi = 1; ii = 0; }
            else if (order == "weight_first") { wi = 0; ii = 1; }
            else return fail("invalid embedding_order attr");
        } else if (!(in[0]->shape.size() >= 2 && in[1]->shape.size() <= 1)) {
            wi = 1;
            ii = 0;
        }
        const Tensor& w = *in[wi];
        const Tensor& idx = *in[ii];
        if (w.shape.size() < 2) return fail("embedding weight must have rank >= 2");
        spec.dtype = DType::F32;
        spec.shape = idx.shape;
        for (size_t d = 1; d < w.shape.size(); ++d) spec.shape.push_back(w.shape[d]);
        specs.push_back(spec);
        return true;
    }

    if (op == "linear") {
        if (!require_inputs(in, 2, error, node)) return false;
        const Tensor& x = *in[0];
        const Tensor& w = *in[1];
        if (w.shape.size() != 2) return fail("linear weight must be rank 2");
        if (x.shape.empty()) return fail("linear input must have rank >= 1");
        int64_t trans = 1;
        if (!attr_int(node, {"transpose_weight", "transpose_b"}, trans)) {
            std::string layout;
            if (attr_string(node, {"weight_layout"}, layout) && layout == "in_out") trans = 0;
        }
        uint64_t k = trans ? w.shape[1] : w.shape[0];
        uint64_t out_features = trans ? w.shape[0] : w.shape[1];
        if (x.shape.back() != k) {
            return fail("linear input feature dim " + std::to_string(x.shape.back()) +
                        " != weight dim " + std::to_string(k));
        }
        spec.dtype = DType::F32;
        spec.shape = x.shape;
        spec.shape.back() = out_features;
        specs.push_back(spec);
        return true;
    }

    if (op == "matmul") {
        if (!require_inputs(in, 2, error, node)) return false;
        std::vector<uint64_t> a = in[0]->shape;
        std::vector<uint64_t> b = in[1]->shape;
        if (a.empty() || b.empty()) return fail("matmul inputs must have rank >= 1");
        bool a_vec = a.size() == 1;
        bool b_vec = b.size() == 1;
        if (a_vec) a.insert(a.begin(), 1);
        if (b_vec) b.push_back(1);
        if (a.size() < 2 || b.size() < 2) return fail("matmul rank invalid");
        uint64_t k = a.back();
        uint64_t bk = b[b.size() - 2];
        if (k != bk) return fail("matmul inner dimensions mismatch");
        uint64_t m = a[a.size() - 2];
        uint64_t n = b.back();
        std::vector<uint64_t> ba(a.begin(), a.end() - 2);
        std::vector<uint64_t> bb(b.begin(), b.end() - 2);
        std::vector<uint64_t> bout;
        if (!broadcast_shape(ba, bb, bout)) return fail("matmul batch dims not broadcastable");
        std::vector<uint64_t> out_shape = bout;
        if (!a_vec) out_shape.push_back(m);
        if (!b_vec) out_shape.push_back(n);
        spec.dtype = DType::F32;
        spec.shape = out_shape;
        specs.push_back(spec);
        return true;
    }

    if (op == "attention") {
        if (!require_inputs(in, 3, error, node)) return false;
        const Tensor& q = *in[0];
        const Tensor& k = *in[1];
        const Tensor& v = *in[2];
        if (q.shape.size() < 2 || k.shape.size() < 2 || v.shape.size() < 2) {
            return fail("attention q/k/v must have rank >= 2");
        }
        if (q.shape.back() != k.shape.back()) return fail("attention q/k head dim mismatch");
        if (k.shape.size() != v.shape.size() || k.shape.size() != q.shape.size()) {
            return fail("attention q/k/v ranks must match");
        }
        for (size_t d = 0; d + 2 < q.shape.size(); ++d) {
            if (q.shape[d] != k.shape[d] || k.shape[d] != v.shape[d]) {
                return fail("attention batch dimensions must match");
            }
        }
        if (k.shape[k.shape.size() - 2] != v.shape[v.shape.size() - 2]) {
            return fail("attention k/v sequence length mismatch");
        }
        spec.dtype = DType::F32;
        spec.shape = q.shape;
        spec.shape.back() = v.shape.back();
        specs.push_back(spec);
        return true;
    }

    if (op == "layernorm" || op == "rmsnorm" || op == "softmax") {
        if (!require_inputs(in, 1, error, node)) return false;
        if (in[0]->shape.empty()) return fail("input must have rank >= 1");
        spec.dtype = DType::F32;
        spec.shape = in[0]->shape;
        specs.push_back(spec);
        return true;
    }

    if (is_unary_op(op)) {
        if (!require_inputs(in, 1, error, node)) return false;
        spec.shape = in[0]->shape;
        spec.dtype = dtype_is_float(in[0]->dtype) ? in[0]->dtype : DType::F32;
        specs.push_back(spec);
        return true;
    }

    if (op == "add" || op == "sub" || op == "mul" || op == "div" ||
        op == "bias_add" || op == "residual_add") {
        if (!require_inputs(in, 2, error, node)) return false;
        std::vector<uint64_t> out_shape;
        if (!broadcast_shape(in[0]->shape, in[1]->shape, out_shape)) {
            return fail("binary op shapes not broadcastable");
        }
        spec.shape = out_shape;
        spec.dtype = promote_float_dtype(in[0]->dtype, in[1]->dtype);
        specs.push_back(spec);
        return true;
    }

    if (is_scalar_binary(op)) {
        if (!require_inputs(in, 1, error, node)) return false;
        spec.shape = in[0]->shape;
        spec.dtype = dtype_is_float(in[0]->dtype) ? in[0]->dtype : DType::F32;
        specs.push_back(spec);
        return true;
    }

    if (op == "transpose") {
        if (!require_inputs(in, 1, error, node)) return false;
        const std::vector<uint64_t>& shape = in[0]->shape;
        std::vector<int64_t> perm;
        bool has_perm = attr_ints(node, {"perm", "axes"}, perm);
        if (!has_perm) {
            for (size_t i = shape.size(); i-- > 0;) perm.push_back((int64_t)i);
        }
        if (perm.size() != shape.size()) return fail("transpose perm rank mismatch");
        std::vector<char> used(shape.size(), 0);
        spec.shape.resize(shape.size());
        for (size_t i = 0; i < perm.size(); ++i) {
            int64_t p = perm[i];
            if (p < 0 || (size_t)p >= shape.size() || used[(size_t)p]) {
                return fail("transpose perm invalid");
            }
            used[(size_t)p] = 1;
            spec.shape[i] = shape[(size_t)p];
        }
        spec.dtype = in[0]->dtype;
        specs.push_back(spec);
        return true;
    }

    if (op == "reshape") {
        if (!require_inputs(in, 1, error, node)) return false;
        uint64_t numel = 0;
        if (!shape_numel(in[0]->shape, numel)) return fail("reshape input numel overflow");
        std::vector<int64_t> target;
        if (!attr_ints(node, {"shape", "out_shape", "new_shape"}, target)) {
            return fail("reshape requires shape attr");
        }
        int neg = -1;
        uint64_t known_prod = 1;
        spec.shape.clear();
        for (size_t i = 0; i < target.size(); ++i) {
            int64_t d = target[i];
            if (d == -1) {
                if (neg >= 0) return fail("reshape has multiple -1 dims");
                neg = (int)i;
                spec.shape.push_back(1);
            } else if (d < 0) {
                return fail("reshape has negative dim");
            } else {
                spec.shape.push_back((uint64_t)d);
                if (!checked_mul(known_prod, (uint64_t)d, known_prod)) {
                    return fail("reshape shape product overflow");
                }
            }
        }
        if (neg >= 0) {
            if (known_prod == 0 || (numel % known_prod) != 0) {
                return fail("reshape cannot resolve -1 dim");
            }
            spec.shape[(size_t)neg] = numel / known_prod;
        } else if (known_prod != numel) {
            return fail("reshape numel mismatch");
        }
        spec.dtype = in[0]->dtype;
        specs.push_back(spec);
        return true;
    }

    if (op == "flatten") {
        if (!require_inputs(in, 1, error, node)) return false;
        uint64_t numel = 0;
        if (!shape_numel(in[0]->shape, numel)) return fail("flatten numel overflow");
        spec.shape = {numel};
        spec.dtype = in[0]->dtype;
        specs.push_back(spec);
        return true;
    }

    if (op == "concat") {
        if (in.empty()) return fail("concat requires inputs");
        for (const Tensor* t : in) {
            if (!t || t->dtype == DType::Unknown) return fail("concat input metadata unknown");
        }
        size_t rank = in[0]->shape.size();
        int64_t axis = -1;
        attr_int(node, {"axis", "dim"}, axis);
        if (axis < 0) axis += (int64_t)rank;
        if (axis < 0 || (size_t)axis >= rank) return fail("concat axis out of range");
        std::vector<uint64_t> shape = in[0]->shape;
        uint64_t sum_axis = 0;
        for (const Tensor* t : in) {
            if (t->shape.size() != rank) return fail("concat rank mismatch");
            for (size_t d = 0; d < rank; ++d) {
                if ((int64_t)d == axis) continue;
                if (t->shape[d] != shape[d]) return fail("concat non-axis dim mismatch");
            }
            if (!checked_add(sum_axis, t->shape[(size_t)axis], sum_axis)) {
                return fail("concat axis sum overflow");
            }
        }
        shape[(size_t)axis] = sum_axis;
        spec.shape = shape;
        spec.dtype = dtype_is_float(in[0]->dtype) ? in[0]->dtype : DType::F32;
        specs.push_back(spec);
        return true;
    }

    if (op == "slice") {
        if (!require_inputs(in, 1, error, node)) return false;
        const std::vector<uint64_t>& shape = in[0]->shape;
        if (shape.empty()) return fail("slice input must have rank >= 1");
        int64_t axis = 0;
        attr_int(node, {"axis", "dim"}, axis);
        if (axis < 0) axis += (int64_t)shape.size();
        if (axis < 0 || (size_t)axis >= shape.size()) return fail("slice axis out of range");
        int64_t dim = (int64_t)shape[(size_t)axis];
        int64_t start = 0, end = dim, step = 1;
        attr_int(node, {"start", "begin", "offset"}, start);
        bool has_end = attr_int(node, {"end", "stop"}, end);
        int64_t length = 0;
        if (!has_end && attr_int(node, {"length", "len", "size"}, length)) {
            if (length < 0) return fail("slice length negative");
            end = start + length;
        }
        attr_int(node, {"step", "stride"}, step);
        if (step <= 0) return fail("slice step must be positive");
        if (start < 0) start += dim;
        if (end < 0) end += dim;
        start = std::max<int64_t>(0, std::min<int64_t>(start, dim));
        end = std::max<int64_t>(0, std::min<int64_t>(end, dim));
        int64_t out_len = end > start ? (end - start + step - 1) / step : 0;
        spec.shape = shape;
        spec.shape[(size_t)axis] = (uint64_t)out_len;
        spec.dtype = in[0]->dtype;
        specs.push_back(spec);
        return true;
    }

    if (op == "gather") {
        if (!require_inputs(in, 2, error, node)) return false;
        const std::vector<uint64_t>& data_shape = in[0]->shape;
        if (data_shape.empty()) return fail("gather data must have rank >= 1");
        int64_t axis = 0;
        attr_int(node, {"axis", "dim"}, axis);
        if (axis < 0) axis += (int64_t)data_shape.size();
        if (axis < 0 || (size_t)axis >= data_shape.size()) {
            return fail("gather axis out of range");
        }
        spec.shape.clear();
        for (size_t d = 0; d < (size_t)axis; ++d) spec.shape.push_back(data_shape[d]);
        for (uint64_t d : in[1]->shape) spec.shape.push_back(d);
        for (size_t d = (size_t)axis + 1; d < data_shape.size(); ++d) {
            spec.shape.push_back(data_shape[d]);
        }
        spec.dtype = in[0]->dtype;
        specs.push_back(spec);
        return true;
    }

    if (op == "cast") {
        if (!require_inputs(in, 1, error, node)) return false;
        DType dt = DType::F32;
        std::string dt_str;
        if (attr_string(node, {"dtype", "out_dtype", "target_dtype"}, dt_str)) {
            if (!parse_dtype(dt_str, dt)) return fail("cast unknown dtype '" + dt_str + "'");
        } else {
            const AttrValue* a = node.attr("dtype");
            if (!a) a = node.attr("out_dtype");
            if (!a) a = node.attr("target_dtype");
            if (a) {
                if (!parse_dtype_attr(*a, dt)) return fail("cast invalid dtype attr");
            }
        }
        spec.dtype = dt;
        spec.shape = in[0]->shape;
        specs.push_back(spec);
        return true;
    }

    if (op == "quantize") {
        if (!require_inputs(in, 1, error, node)) return false;
        DType dt = DType::I8;
        std::string dt_str;
        if (attr_string(node, {"dtype", "out_dtype"}, dt_str)) {
            if (!parse_dtype(dt_str, dt)) return fail("quantize unknown dtype");
        } else {
            int64_t dv = 0;
            if (attr_int(node, {"dtype", "out_dtype"}, dv) && dv > 0 &&
                dv <= (int64_t)DType::F64) {
                dt = (DType)dv;
            }
        }
        if (dt != DType::I8 && dt != DType::U8 && dt != DType::I4) {
            return fail("quantize output dtype must be i8/u8/i4");
        }
        spec.dtype = dt;
        spec.shape = in[0]->shape;
        specs.push_back(spec);
        return true;
    }

    if (op == "dequantize") {
        if (!require_inputs(in, 1, error, node)) return false;
        DType dt = DType::F32;
        std::string dt_str;
        if (attr_string(node, {"out_dtype", "dtype"}, dt_str)) {
            if (!parse_dtype(dt_str, dt)) return fail("dequantize unknown dtype");
        }
        spec.dtype = dt;
        spec.shape = in[0]->shape;
        specs.push_back(spec);
        return true;
    }

    if (op == "cross_entropy") {
        if (!require_inputs(in, 2, error, node)) return false;
        const std::vector<uint64_t>& ls = in[0]->shape;
        if (ls.empty()) return fail("cross_entropy logits must have rank >= 1");
        uint64_t c = ls.back();
        if (c == 0) return fail("cross_entropy class count is 0");
        uint64_t numel = 0;
        if (!shape_numel(ls, numel)) return fail("cross_entropy logits numel overflow");
        uint64_t n = numel / c;
        bool none = false;
        reduction_is_mean(node, none);
        if (none) spec.shape = {n};
        else spec.shape = {1};
        spec.dtype = DType::F32;
        specs.push_back(spec);
        return true;
    }

    if (op == "mse_loss" || op == "l1_loss") {
        if (!require_inputs(in, 2, error, node)) return false;
        std::vector<uint64_t> bshape;
        if (!broadcast_shape(in[0]->shape, in[1]->shape, bshape)) {
            return fail("loss shapes not broadcastable");
        }
        bool none = false;
        reduction_is_mean(node, none);
        if (none) spec.shape = bshape;
        else spec.shape = {1};
        spec.dtype = DType::F32;
        specs.push_back(spec);
        return true;
    }

    if (op == "mean" || op == "sum") {
        if (!require_inputs(in, 1, error, node)) return false;
        std::vector<int64_t> axes;
        bool has_axes = attr_ints(node, {"axis", "axes", "dim"}, axes);
        int64_t keepdims = 0;
        attr_int(node, {"keepdims", "keep_dims"}, keepdims);
        std::vector<uint64_t> shape = in[0]->shape;
        if (!has_axes || axes.empty()) {
            if (keepdims) shape.assign(shape.size(), 1);
            else shape.clear();
            if (shape.empty()) shape.push_back(1);
        } else {
            std::vector<char> reduce(shape.size(), 0);
            for (int64_t a : axes) {
                if (a < 0) a += (int64_t)shape.size();
                if (a < 0 || (size_t)a >= shape.size()) return fail("reduce axis out of range");
                reduce[(size_t)a] = 1;
            }
            std::vector<uint64_t> out;
            for (size_t d = 0; d < shape.size(); ++d) {
                if (reduce[d]) {
                    if (keepdims) out.push_back(1);
                } else {
                    out.push_back(shape[d]);
                }
            }
            if (out.empty()) out.push_back(1);
            shape = out;
        }
        spec.shape = shape;
        spec.dtype = DType::F32;
        specs.push_back(spec);
        return true;
    }

    if (op == "rope") {
        if (!require_inputs(in, 1, error, node)) return false;
        if (in[0]->shape.empty()) return fail("rope input must have rank >= 1");
        spec.shape = in[0]->shape;
        spec.dtype = dtype_is_float(in[0]->dtype) ? in[0]->dtype : DType::F32;
        specs.push_back(spec);
        return true;
    }

    return fail("unsupported op for shape inference (provide out_shape/out_dtype attrs)");
}

bool infer_node_outputs(const GraphNode& node, const std::vector<const Tensor*>& inputs,
                        std::vector<OutputSpec>& specs, std::string& error) {
    specs.clear();
    const size_t oc = node.outputs.size();
    if (oc == 0) return true;

    std::vector<OutputSpec> defaults;
    std::string op_err;
    bool op_ok = infer_op(node, inputs, defaults, op_err);
    if (op_ok && defaults.size() < oc) {
        op_ok = false;
        op_err = "op inferred fewer outputs than node declares";
    }

    for (size_t k = 0; k < oc; ++k) {
        bool has_shape = false;
        bool has_dtype = false;
        std::vector<uint64_t> shape;
        DType dtype = DType::Unknown;

        const AttrValue* shape_attr = node.attr("out_shape_" + std::to_string(k));
        if (!shape_attr && k == 0) {
            shape_attr = node.attr("out_shape");
            if (!shape_attr) shape_attr = node.attr("output_shape");
        }
        if (shape_attr) {
            std::vector<int64_t> vals;
            if (!shape_attr->as_ints(vals)) {
                error = "node " + std::to_string(node.id) + " invalid out_shape attr";
                return false;
            }
            shape.clear();
            for (int64_t v : vals) {
                if (v < 0) {
                    error = "node " + std::to_string(node.id) + " negative out_shape dim";
                    return false;
                }
                shape.push_back((uint64_t)v);
            }
            has_shape = true;
        }

        const AttrValue* dtype_attr = node.attr("out_dtype_" + std::to_string(k));
        if (!dtype_attr && k == 0) {
            dtype_attr = node.attr("out_dtype");
            if (!dtype_attr) dtype_attr = node.attr("output_dtype");
            if (!dtype_attr) dtype_attr = node.attr("dtype");
        }
        if (dtype_attr) {
            if (!parse_dtype_attr(*dtype_attr, dtype)) {
                error = "node " + std::to_string(node.id) + " invalid out_dtype attr";
                return false;
            }
            has_dtype = true;
        }

        if (op_ok && k < defaults.size()) {
            if (!has_shape) shape = defaults[k].shape;
            if (!has_dtype) dtype = defaults[k].dtype;
        } else {
            if (!has_shape || !has_dtype) {
                error = op_err.empty()
                            ? ("node " + std::to_string(node.id) +
                               " output metadata missing explicit out_shape/out_dtype")
                            : op_err;
                return false;
            }
        }
        if (dtype == DType::Unknown) {
            error = op_err.empty() ? "output dtype unknown" : op_err;
            return false;
        }
        OutputSpec s;
        s.dtype = dtype;
        s.shape = shape;
        specs.push_back(std::move(s));
    }
    return true;
}

} // namespace exec_impl
} // namespace runtime
} // namespace qwan
