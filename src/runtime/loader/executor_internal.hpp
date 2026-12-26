// Internal helpers shared by A14 executor translation units.
#pragma once

#include "executor.hpp"
#include "format_internal.hpp"

#include <algorithm>
#include <cfloat>
#include <cmath>
#include <cstring>
#include <initializer_list>
#include <limits>
#include <sstream>
#include <unordered_set>

namespace qwan {
namespace runtime {
namespace exec_impl {

using namespace wire;

struct OutputSpec {
    DType dtype = DType::F32;
    std::vector<uint64_t> shape;
};

inline bool shape_numel(const std::vector<uint64_t>& shape, uint64_t& n) {
    n = 1;
    for (uint64_t d : shape) {
        if (!checked_mul(n, d, n)) return false;
    }
    return true;
}

inline std::string canonical_op(const std::string& op) {
    if (op == "dense" || op == "fully_connected") return "linear";
    if (op == "bmm" || op == "batch_matmul") return "matmul";
    if (op == "multi_head_attention" || op == "scaled_dot_product_attention" ||
        op == "flash_attention")
        return "attention";
    if (op == "layer_norm") return "layernorm";
    if (op == "rms_norm") return "rmsnorm";
    if (op == "swish") return "silu";
    if (op == "noop" || op == "dropout" || op == "identity") return "identity";
    if (op == "log_softmax") return "softmax";
    if (op == "quantize_per_tensor") return "quantize";
    if (op == "concatenate") return "concat";
    if (op == "cross_entropy_loss" || op == "nll_loss") return "cross_entropy";
    if (op == "rotary_embedding") return "rope";
    return op;
}

inline bool attr_int(const GraphNode& n, std::initializer_list<const char*> keys,
                     int64_t& out) {
    for (const char* k : keys) {
        const AttrValue* a = n.attr(k);
        if (a && a->as_int(out)) return true;
    }
    return false;
}

inline bool attr_float(const GraphNode& n, std::initializer_list<const char*> keys,
                       double& out) {
    for (const char* k : keys) {
        const AttrValue* a = n.attr(k);
        if (a && a->as_float(out)) return true;
    }
    return false;
}

inline bool attr_string(const GraphNode& n, std::initializer_list<const char*> keys,
                        std::string& out) {
    for (const char* k : keys) {
        const AttrValue* a = n.attr(k);
        if (a && a->as_string(out)) return true;
    }
    return false;
}

inline bool attr_ints(const GraphNode& n, std::initializer_list<const char*> keys,
                      std::vector<int64_t>& out) {
    for (const char* k : keys) {
        const AttrValue* a = n.attr(k);
        if (a && a->as_ints(out)) return true;
    }
    return false;
}

inline bool parse_dtype_attr(const AttrValue& a, DType& out) {
    if (a.kind == AttrValue::Kind::String) return parse_dtype(a.s, out);
    int64_t v = 0;
    if (!a.as_int(v)) return false;
    if (v <= 0 || v > (int64_t)DType::F64) return false;
    out = (DType)v;
    return true;
}

inline bool broadcast_shape(const std::vector<uint64_t>& a,
                            const std::vector<uint64_t>& b,
                            std::vector<uint64_t>& out) {
    size_t rank = std::max(a.size(), b.size());
    out.assign(rank, 1);
    for (size_t i = 0; i < rank; ++i) {
        size_t ia = a.size() - rank + i;
        size_t ib = b.size() - rank + i;
        uint64_t da = (i < rank - a.size()) ? 1 : a[ia];
        uint64_t db = (i < rank - b.size()) ? 1 : b[ib];
        if (da == db) {
            out[i] = da;
        } else if (da == 1) {
            out[i] = db;
        } else if (db == 1) {
            out[i] = da;
        } else {
            return false;
        }
    }
    return true;
}

inline uint64_t broadcast_offset(uint64_t out_flat, const std::vector<uint64_t>& out_shape,
                                 const std::vector<uint64_t>& in_shape) {
    if (in_shape.empty()) return 0;
    std::vector<uint64_t> in_strides(in_shape.size(), 1);
    for (size_t i = in_shape.size(); i-- > 1;) {
        in_strides[i - 1] = in_strides[i] * in_shape[i];
    }
    uint64_t off = 0;
    uint64_t rem = out_flat;
    for (size_t i = out_shape.size(); i-- > 0;) {
        uint64_t dim = out_shape[i];
        uint64_t coord = dim == 0 ? 0 : rem % dim;
        if (dim != 0) rem /= dim;
        size_t depth = out_shape.size() - i;  // 1-based from trailing
        if (depth <= in_shape.size()) {
            size_t idx = in_shape.size() - depth;
            if (in_shape[idx] != 1) off += coord * in_strides[idx];
        }
    }
    return off;
}

inline bool output_ok(const Tensor& out, uint64_t need_numel, std::string& err,
                      const char* op) {
    if (out.dtype == DType::Unknown) {
        err = std::string(op) + ": output dtype unknown";
        return false;
    }
    uint64_t bytes = 0;
    if (!dtype_storage_bytes(out.dtype, need_numel, bytes)) {
        err = std::string(op) + ": output size overflow";
        return false;
    }
    if (out.numel() < need_numel) {
        err = std::string(op) + ": output shape too small";
        return false;
    }
    if (out.bytes < bytes) {
        err = std::string(op) + ": output buffer too small";
        return false;
    }
    if (bytes > 0 && out.data == nullptr) {
        err = std::string(op) + ": output buffer is null";
        return false;
    }
    return true;
}

inline uint64_t quant_param_index(const Tensor& t, uint64_t flat, size_t param_count) {
    if (param_count <= 1) return 0;
    if (t.quant.group_size > 0) {
        uint64_t idx = flat / t.quant.group_size;
        return idx < param_count ? idx : param_count - 1;
    }
    uint64_t n = 1;
    for (uint64_t d : t.shape) n *= d;
    if (n == 0) return 0;
    if (param_count == n) return flat < n ? flat : n - 1;
    if (t.shape.size() >= 2 && param_count == t.shape[0]) {
        uint64_t row = n / t.shape[0];
        if (row == 0) row = 1;
        uint64_t idx = flat / row;
        return idx < param_count ? idx : param_count - 1;
    }
    if (!t.shape.empty() && param_count == t.shape.back()) {
        return flat % param_count;
    }
    return flat % param_count;
}

inline double read_f64_le(const uint8_t* p) {
    uint64_t u = read_u64(p);
    double d;
    std::memcpy(&d, &u, 8);
    return d;
}
inline void write_f64_le(uint8_t* p, double d) {
    uint64_t u;
    std::memcpy(&u, &d, 8);
    write_u64(p, u);
}

inline float quant_scale_at(const Tensor& t, uint64_t flat) {
    if (t.quant.scales.empty()) return 1.0f;
    uint64_t idx = quant_param_index(t, flat, t.quant.scales.size());
    return t.quant.scales[(size_t)idx];
}
inline float quant_zero_at(const Tensor& t, uint64_t flat) {
    if (t.quant.zero_points.empty()) return 0.0f;
    uint64_t idx = quant_param_index(t, flat, t.quant.zero_points.size());
    return t.quant.zero_points[(size_t)idx];
}

// Reads any supported dtype as f32 (dequantizing I8/U8/I4 when scales exist).
inline float read_as_float(const Tensor& t, uint64_t idx) {
    if (!t.data) return 0.0f;
    switch (t.dtype) {
        case DType::F32:
            return read_f32(t.data + idx * 4);
        case DType::F16:
            return f16_bits_to_f32(read_u16(t.data + idx * 2));
        case DType::BF16:
            return bf16_bits_to_f32(read_u16(t.data + idx * 2));
        case DType::F64:
            return (float)read_f64_le(t.data + idx * 8);
        case DType::I8: {
            int8_t q = (int8_t)t.data[idx];
            if (!t.quant.scales.empty()) {
                return ((float)q - quant_zero_at(t, idx)) * quant_scale_at(t, idx);
            }
            return (float)q;
        }
        case DType::U8: {
            uint8_t q = t.data[idx];
            if (!t.quant.scales.empty()) {
                return ((float)q - quant_zero_at(t, idx)) * quant_scale_at(t, idx);
            }
            return (float)q;
        }
        case DType::I4: {
            uint8_t b = t.data[idx / 2];
            uint8_t nib = (idx & 1) ? (uint8_t)((b >> 4) & 0x0F) : (uint8_t)(b & 0x0F);
            int v = (nib & 0x08) ? (int)nib - 16 : (int)nib;
            if (!t.quant.scales.empty()) {
                return ((float)v - quant_zero_at(t, idx)) * quant_scale_at(t, idx);
            }
            return (float)v;
        }
        case DType::I32:
            return (float)(int32_t)read_u32(t.data + idx * 4);
        case DType::U32:
            return (float)read_u32(t.data + idx * 4);
        case DType::I64:
            return (float)(int64_t)read_u64(t.data + idx * 8);
        case DType::U64:
            return (float)read_u64(t.data + idx * 8);
        default:
            return 0.0f;
    }
}

// Writes f32 into any supported dtype (quantizing if the tensor has scales).
inline void write_from_float(Tensor& t, uint64_t idx, float v) {
    if (!t.data) return;
    switch (t.dtype) {
        case DType::F32:
            write_f32(t.data + idx * 4, v);
            return;
        case DType::F16:
            write_u16(t.data + idx * 2, f32_to_f16_bits(v));
            return;
        case DType::BF16:
            write_u16(t.data + idx * 2, f32_to_bf16_bits(v));
            return;
        case DType::F64:
            write_f64_le(t.data + idx * 8, (double)v);
            return;
        case DType::I8: {
            float scale = quant_scale_at(t, idx);
            float zp = quant_zero_at(t, idx);
            float qf = t.quant.scales.empty() ? v : v / (scale == 0 ? 1.0f : scale) + zp;
            int q = (int)std::llround(qf);
            if (q < -128) q = -128;
            if (q > 127) q = 127;
            t.data[idx] = (uint8_t)(int8_t)q;
            return;
        }
        case DType::U8: {
            float scale = quant_scale_at(t, idx);
            float zp = quant_zero_at(t, idx);
            float qf = t.quant.scales.empty() ? v : v / (scale == 0 ? 1.0f : scale) + zp;
            int q = (int)std::llround(qf);
            if (q < 0) q = 0;
            if (q > 255) q = 255;
            t.data[idx] = (uint8_t)q;
            return;
        }
        case DType::I4: {
            float scale = quant_scale_at(t, idx);
            float zp = quant_zero_at(t, idx);
            float qf = t.quant.scales.empty() ? v : v / (scale == 0 ? 1.0f : scale) + zp;
            int q = (int)std::llround(qf);
            if (q < -8) q = -8;
            if (q > 7) q = 7;
            uint8_t nib = (uint8_t)(q & 0x0F);
            uint8_t& b = t.data[idx / 2];
            if (idx & 1) {
                b = (uint8_t)((b & 0x0F) | (nib << 4));
            } else {
                b = (uint8_t)((b & 0xF0) | nib);
            }
            return;
        }
        case DType::I32: {
            int64_t q = std::llround((double)v);
            if (q < INT32_MIN) q = INT32_MIN;
            if (q > INT32_MAX) q = INT32_MAX;
            write_u32(t.data + idx * 4, (uint32_t)(int32_t)q);
            return;
        }
        case DType::U32: {
            int64_t q = std::llround((double)v);
            if (q < 0) q = 0;
            if (q > (int64_t)UINT32_MAX) q = (int64_t)UINT32_MAX;
            write_u32(t.data + idx * 4, (uint32_t)q);
            return;
        }
        case DType::I64: {
            int64_t q = (int64_t)std::llround((double)v);
            write_u64(t.data + idx * 8, (uint64_t)q);
            return;
        }
        case DType::U64: {
            uint64_t q = v <= 0 ? 0 : (uint64_t)v;
            write_u64(t.data + idx * 8, q);
            return;
        }
        default:
            return;
    }
}

inline DType promote_float_dtype(DType a, DType b) {
    if (a == b && dtype_is_float(a)) return a;
    return DType::F32;
}

inline bool reduction_is_mean(const GraphNode& node, bool& none) {
    std::string r;
    if (attr_string(node, {"reduction", "reduce"}, r)) {
        if (r == "none") {
            none = true;
            return false;
        }
        none = false;
        return r == "mean" || r == "avg" || r == "average";
    }
    int64_t v = 0;
    if (attr_int(node, {"reduction"}, v)) {
        none = (v == 0);
        return v != 1;
    }
    none = false;
    return true;  // default mean
}

// Inference implemented in executor_infer.cpp.
bool infer_op(const GraphNode& node, const std::vector<const Tensor*>& inputs,
              std::vector<OutputSpec>& specs, std::string& error);
bool infer_node_outputs(const GraphNode& node,
                        const std::vector<const Tensor*>& inputs,
                        std::vector<OutputSpec>& specs, std::string& error);

// Kernel implementation and registry metadata implemented in executor_kernels.cpp.
bool run_builtin_kernel(KernelContext& ctx, std::string& error);
const std::vector<std::string>& builtin_op_names();

} // namespace exec_impl
} // namespace runtime
} // namespace qwan
