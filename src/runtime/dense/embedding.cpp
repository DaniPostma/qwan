// QWAN runtime dense kernels: embedding lookup, scatter-add backward, and
// quantized-table dequantization path.
#include "embedding.hpp"

#include <cstdint>
#include <limits>
#include <vector>

namespace qwan {
namespace dense {
namespace {

inline Status validate_ids(const ConstTensorView& ids, const char* who) {
    Status st = check_view(ids, who);
    if (!st.ok()) return st;
    if (ids.dtype != DType::I32 && ids.dtype != DType::I64) {
        return Status::error(StatusCode::DTypeMismatch,
                             std::string(who) + ": ids must be i32 or i64");
    }
    if (ids.rank() < 1) {
        return Status::error(StatusCode::InvalidArgument,
                             std::string(who) + ": ids must have rank >= 1");
    }
    return Status::success();
}

inline int64_t read_id(const ConstTensorView& ids, int64_t flat) {
    const int64_t off = unravel_offset(flat, ids.shape, ids.strides);
    if (ids.dtype == DType::I32) {
        return static_cast<int64_t>(ids.data_as<int32_t>()[off]);
    }
    return ids.data_as<int64_t>()[off];
}

Status validate_out_for_ids(const TensorView& out, const ConstTensorView& ids,
                            int64_t dim, const char* who) {
    Status st = check_view(out, who);
    if (!st.ok()) return st;
    if (out.dtype != DType::F32) {
        return Status::error(StatusCode::DTypeMismatch,
                             std::string(who) + ": out must be f32");
    }
    if (out.rank() != ids.rank() + 1) {
        return Status::error(StatusCode::ShapeMismatch,
                             std::string(who) + ": out rank mismatch");
    }
    for (size_t i = 0; i < ids.shape.size(); ++i) {
        if (out.shape[i] != ids.shape[i]) {
            return Status::error(StatusCode::ShapeMismatch,
                                 std::string(who) +
                                     ": out leading shape mismatch");
        }
    }
    if (out.shape.back() != dim) {
        return Status::error(StatusCode::ShapeMismatch,
                             std::string(who) +
                                 ": out last dim must equal embedding_dim");
    }
    return Status::success();
}

}  // namespace

Status validate_quant_embedding(const QuantEmbeddingTable& table,
                                std::string* error) {
    auto fail = [&](const std::string& msg) {
        if (error != nullptr) *error = msg;
        return Status::error(StatusCode::InvalidArgument, msg);
    };
    if (table.vocab < 0 || table.dim < 0) {
        return fail("quant_embedding: negative dimension");
    }
    if (table.vocab == 0 || table.dim == 0) {
        if (error != nullptr) error->clear();
        return Status::success();
    }
    if (table.data == nullptr) {
        return fail("quant_embedding: null data pointer");
    }
    const int64_t min_stride =
        table.int4 ? (table.dim + 1) / 2 : table.dim;
    if (table.row_stride_bytes != 0 && table.row_stride_bytes < min_stride) {
        return fail("quant_embedding: row_stride_bytes too small");
    }
    // Overflow guard for the byte span.
    const int64_t stride =
        table.row_stride_bytes != 0 ? table.row_stride_bytes : min_stride;
    if (table.vocab > 0 &&
        stride > std::numeric_limits<int64_t>::max() / table.vocab) {
        return fail("quant_embedding: byte span overflow");
    }
    if (error != nullptr) error->clear();
    return Status::success();
}

float quant_embedding_lookup(const QuantEmbeddingTable& table, int64_t row,
                             int64_t col) {
    const int64_t row_bytes =
        table.row_stride_bytes != 0
            ? table.row_stride_bytes
            : (table.int4 ? (table.dim + 1) / 2 : table.dim);
    const uint8_t* row_ptr = table.data + row * row_bytes;
    int32_t q = 0;
    if (table.int4) {
        const uint8_t byte = row_ptr[col >> 1];
        q = static_cast<int32_t>(unpack_signed_int4(byte,
                                                    static_cast<int>(col & 1)));
    } else {
        q = static_cast<int32_t>(
            reinterpret_cast<const int8_t*>(row_ptr)[col]);
    }
    const float scale = table.scales != nullptr ? table.scales[row] : 1.0f;
    const float zp = table.zero_points != nullptr ? table.zero_points[row] : 0.0f;
    return (static_cast<float>(q) - zp) * scale;
}

Status embedding_forward(const ConstTensorView& ids,
                         const ConstTensorView& table, const TensorView& out,
                         float scale, int64_t padding_id,
                         bool skip_padding) {
    Status st = validate_ids(ids, "embedding_forward.ids");
    if (!st.ok()) return st;
    st = check_view(table, "embedding_forward.table");
    if (!st.ok()) return st;
    if (table.dtype != DType::F32 || table.rank() != 2) {
        return Status::error(StatusCode::InvalidArgument,
                             "embedding_forward: table must be f32 rank 2");
    }
    const int64_t vocab = table.shape[0];
    const int64_t dim = table.shape[1];
    st = validate_out_for_ids(out, ids, dim, "embedding_forward.out");
    if (!st.ok()) return st;

    const int64_t token_count = numel(ids.shape);
    if (token_count == 0 || dim == 0) return Status::success();

    const float* table_ptr = table.data_as<float>();
    float* out_ptr = out.data_as<float>();
    const Strides out_lead(out.strides.begin(), out.strides.end() - 1);
    const int64_t out_col_stride = out.strides.back();

    for (int64_t t = 0; t < token_count; ++t) {
        const int64_t id = read_id(ids, t);
        const int64_t out_base = unravel_offset(t, ids.shape, out_lead);
        if (skip_padding && id == padding_id) {
            for (int64_t j = 0; j < dim; ++j) {
                out_ptr[out_base + j * out_col_stride] = 0.0f;
            }
            continue;
        }
        if (id < 0 || id >= vocab) {
            return Status::error(StatusCode::OutOfBounds,
                                 "embedding_forward: token id out of range");
        }
        const int64_t table_base = id * table.strides[0];
        for (int64_t j = 0; j < dim; ++j) {
            out_ptr[out_base + j * out_col_stride] =
                table_ptr[table_base + j * table.strides[1]] * scale;
        }
    }
    return Status::success();
}

Status embedding_backward(const ConstTensorView& ids,
                          const ConstTensorView& grad_out,
                          const TensorView& grad_table, float scale,
                          int64_t padding_id, bool skip_padding) {
    Status st = validate_ids(ids, "embedding_backward.ids");
    if (!st.ok()) return st;
    st = check_view(grad_table, "embedding_backward.grad_table");
    if (!st.ok()) return st;
    if (grad_table.dtype != DType::F32 || grad_table.rank() != 2) {
        return Status::error(StatusCode::InvalidArgument,
                             "embedding_backward: grad_table must be f32 rank 2");
    }
    const int64_t vocab = grad_table.shape[0];
    const int64_t dim = grad_table.shape[1];
    st = check_view(grad_out, "embedding_backward.grad_out");
    if (!st.ok()) return st;
    if (grad_out.dtype != DType::F32) {
        return Status::error(StatusCode::DTypeMismatch,
                             "embedding_backward: grad_out must be f32");
    }
    if (grad_out.rank() != ids.rank() + 1) {
        return Status::error(StatusCode::ShapeMismatch,
                             "embedding_backward: grad_out rank mismatch");
    }
    for (size_t i = 0; i < ids.shape.size(); ++i) {
        if (grad_out.shape[i] != ids.shape[i]) {
            return Status::error(StatusCode::ShapeMismatch,
                                 "embedding_backward: grad_out leading shape mismatch");
        }
    }
    if (grad_out.shape.back() != dim) {
        return Status::error(StatusCode::ShapeMismatch,
                             "embedding_backward: grad_out last dim mismatch");
    }

    const int64_t token_count = numel(ids.shape);
    if (token_count == 0 || dim == 0) return Status::success();

    const float* go_ptr = grad_out.data_as<float>();
    float* gt_ptr = grad_table.data_as<float>();
    const Strides go_lead(grad_out.strides.begin(), grad_out.strides.end() - 1);
    const int64_t go_col_stride = grad_out.strides.back();

    for (int64_t t = 0; t < token_count; ++t) {
        const int64_t id = read_id(ids, t);
        if (skip_padding && id == padding_id) continue;
        if (id < 0 || id >= vocab) {
            return Status::error(StatusCode::OutOfBounds,
                                 "embedding_backward: token id out of range");
        }
        const int64_t go_base = unravel_offset(t, ids.shape, go_lead);
        const int64_t gt_base = id * grad_table.strides[0];
        for (int64_t j = 0; j < dim; ++j) {
            const float g = go_ptr[go_base + j * go_col_stride];
            const int64_t off =
                gt_base + j * grad_table.strides[1];
            gt_ptr[off] += scale * g;
        }
    }
    return Status::success();
}

Status embedding_forward_quantized(const ConstTensorView& ids,
                                   const QuantEmbeddingTable& table,
                                   const TensorView& out, float scale,
                                   int64_t padding_id, bool skip_padding) {
    std::string err;
    Status st = validate_quant_embedding(table, &err);
    if (!st.ok()) return st;
    st = validate_ids(ids, "embedding_forward_quantized.ids");
    if (!st.ok()) return st;
    st = validate_out_for_ids(out, ids, table.dim,
                              "embedding_forward_quantized.out");
    if (!st.ok()) return st;

    const int64_t token_count = numel(ids.shape);
    if (token_count == 0 || table.dim == 0) return Status::success();

    float* out_ptr = out.data_as<float>();
    const Strides out_lead(out.strides.begin(), out.strides.end() - 1);
    const int64_t out_col_stride = out.strides.back();

    for (int64_t t = 0; t < token_count; ++t) {
        const int64_t id = read_id(ids, t);
        const int64_t out_base = unravel_offset(t, ids.shape, out_lead);
        if (skip_padding && id == padding_id) {
            for (int64_t j = 0; j < table.dim; ++j) {
                out_ptr[out_base + j * out_col_stride] = 0.0f;
            }
            continue;
        }
        if (id < 0 || id >= table.vocab) {
            return Status::error(StatusCode::OutOfBounds,
                                 "embedding_forward_quantized: token id out of range");
        }
        for (int64_t j = 0; j < table.dim; ++j) {
            out_ptr[out_base + j * out_col_stride] =
                quant_embedding_lookup(table, id, j) * scale;
        }
    }
    return Status::success();
}

}  // namespace dense
}  // namespace qwan
