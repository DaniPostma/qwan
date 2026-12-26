// QWAN runtime dense kernels: batching, concat/split, padding, packing and
// masking helpers.
#include "batching.hpp"

#include <cstdint>
#include <cstring>
#include <limits>
#include <string>
#include <vector>

namespace qwan {
namespace dense {
namespace {

size_t elem_bytes(DType dt) {
    switch (dt) {
        case DType::F32:
        case DType::I32:
            return 4;
        case DType::I64:
            return 8;
        case DType::I8:
        case DType::U8:
            return 1;
        case DType::I4:
            return 0;
    }
    return 0;
}

bool trailing_product(const Shape& shape, size_t start, int64_t& out) {
    int64_t p = 1;
    for (size_t i = start; i < shape.size(); ++i) {
        if (shape[i] < 0) return false;
        if (shape[i] == 0) {
            p = 0;
            continue;
        }
        if (p != 0 &&
            p > std::numeric_limits<int64_t>::max() / shape[i]) {
            return false;
        }
        p *= shape[i];
    }
    out = p;
    return true;
}

Status fill_f32(TensorView v, float value) {
    if (v.dtype != DType::F32) {
        return Status::error(StatusCode::DTypeMismatch,
                             "fill_f32: expected f32 view");
    }
    const int64_t n = numel(v.shape);
    float* p = v.data_as<float>();
    for (int64_t i = 0; i < n; ++i) {
        p[unravel_offset(i, v.shape, v.strides)] = value;
    }
    return Status::success();
}

Status fill_ids(TensorView v, int64_t value) {
    const int64_t n = numel(v.shape);
    switch (v.dtype) {
        case DType::I32: {
            int32_t* p = v.data_as<int32_t>();
            const int32_t val = static_cast<int32_t>(value);
            for (int64_t i = 0; i < n; ++i) {
                p[unravel_offset(i, v.shape, v.strides)] = val;
            }
            return Status::success();
        }
        case DType::I64: {
            int64_t* p = v.data_as<int64_t>();
            for (int64_t i = 0; i < n; ++i) {
                p[unravel_offset(i, v.shape, v.strides)] = value;
            }
            return Status::success();
        }
        default:
            return Status::error(StatusCode::DTypeMismatch,
                                 "fill_ids: expected i32 or i64 view");
    }
}

// Copies a slice described by per-dimension extents and full-rank origins.
Status copy_region(const ConstTensorView& src, const TensorView& dst,
                   const Shape& src_origin, const Shape& dst_origin,
                   const Shape& extents) {
    const size_t rank = extents.size();
    if (src.rank() != static_cast<int64_t>(rank) ||
        dst.rank() != static_cast<int64_t>(rank) ||
        src_origin.size() != rank || dst_origin.size() != rank) {
        return Status::error(StatusCode::InvalidArgument,
                             "copy_region: rank mismatch");
    }
    if (src.dtype != dst.dtype) {
        return Status::error(StatusCode::DTypeMismatch,
                             "copy_region: dtype mismatch");
    }
    const size_t es = elem_bytes(src.dtype);
    if (es == 0) {
        return Status::error(StatusCode::NotImplemented,
                             "copy_region: packed int4 views are not supported");
    }
    int64_t count = 1;
    for (int64_t e : extents) {
        if (e < 0) {
            return Status::error(StatusCode::InvalidArgument,
                                 "copy_region: negative extent");
        }
        if (e == 0) return Status::success();
        if (count > std::numeric_limits<int64_t>::max() / e) {
            return Status::error(StatusCode::InvalidArgument,
                                 "copy_region: extent overflow");
        }
        count *= e;
    }
    if (src.data == nullptr || dst.data == nullptr) {
        return Status::error(StatusCode::InvalidArgument,
                             "copy_region: null data pointer");
    }

    int64_t src_off = 0;
    int64_t dst_off = 0;
    for (size_t d = 0; d < rank; ++d) {
        src_off += src_origin[d] * src.strides[d];
        dst_off += dst_origin[d] * dst.strides[d];
    }
    const unsigned char* sp = static_cast<const unsigned char*>(src.data);
    unsigned char* dp = static_cast<unsigned char*>(dst.data);

    Shape idx(rank, 0);
    int64_t so = src_off;
    int64_t doff = dst_off;
    for (;;) {
        std::memcpy(dp + doff * static_cast<int64_t>(es),
                    sp + so * static_cast<int64_t>(es), es);
        int64_t d = static_cast<int64_t>(rank) - 1;
        while (d >= 0) {
            const size_t ud = static_cast<size_t>(d);
            idx[ud] += 1;
            so += src.strides[ud];
            doff += dst.strides[ud];
            if (idx[ud] < extents[ud]) break;
            so -= extents[ud] * src.strides[ud];
            doff -= extents[ud] * dst.strides[ud];
            idx[ud] = 0;
            --d;
        }
        if (d < 0) break;
    }
    return Status::success();
}

Status pad_impl(const std::vector<ConstTensorView>& sequences,
                const TensorView& padded_out, bool ids_mode, float fpad,
                int64_t ipad, BatchDescriptor* desc) {
    Status st = check_view(padded_out, "pad_sequences.padded_out");
    if (!st.ok()) return st;
    if (ids_mode) {
        if (padded_out.dtype != DType::I32 &&
            padded_out.dtype != DType::I64) {
            return Status::error(StatusCode::DTypeMismatch,
                                 "pad_sequences_ids: padded_out must be i32 or i64");
        }
    } else if (padded_out.dtype != DType::F32) {
        return Status::error(StatusCode::DTypeMismatch,
                             "pad_sequences_f32: padded_out must be f32");
    }
    if (padded_out.rank() < 2) {
        return Status::error(StatusCode::InvalidArgument,
                             "pad_sequences: padded_out must have rank >= 2");
    }

    std::vector<int64_t> lengths;
    lengths.reserve(sequences.size());
    if (sequences.empty()) {
        if (padded_out.shape[0] != 0) {
            return Status::error(StatusCode::ShapeMismatch,
                                 "pad_sequences: empty sequence list requires B == 0");
        }
    } else {
        const int64_t seq_rank = sequences[0].rank();
        if (seq_rank < 1 || padded_out.rank() != seq_rank + 1) {
            return Status::error(StatusCode::ShapeMismatch,
                                 "pad_sequences: rank mismatch");
        }
        if (padded_out.shape[0] !=
            static_cast<int64_t>(sequences.size())) {
            return Status::error(StatusCode::ShapeMismatch,
                                 "pad_sequences: batch size mismatch");
        }
        for (const auto& seq : sequences) {
            st = check_view(seq, "pad_sequences.sequence");
            if (!st.ok()) return st;
            if (seq.dtype != padded_out.dtype ||
                seq.rank() != seq_rank) {
                return Status::error(StatusCode::ShapeMismatch,
                                     "pad_sequences: sequence dtype/rank mismatch");
            }
            for (size_t d = 1; d < seq.shape.size(); ++d) {
                if (seq.shape[d] != padded_out.shape[d + 1]) {
                    return Status::error(StatusCode::ShapeMismatch,
                                         "pad_sequences: trailing shape mismatch");
                }
            }
            if (seq.shape[0] > padded_out.shape[1]) {
                return Status::error(StatusCode::ShapeMismatch,
                                     "pad_sequences: sequence longer than max_length");
            }
            lengths.push_back(seq.shape[0]);
        }
    }

    if (ids_mode) {
        st = fill_ids(padded_out, ipad);
    } else {
        st = fill_f32(padded_out, fpad);
    }
    if (!st.ok()) return st;

    const int64_t seq_rank = padded_out.rank() - 1;
    for (size_t i = 0; i < sequences.size(); ++i) {
        const ConstTensorView& seq = sequences[i];
        // Add a dummy leading batch dim of extent 1 for a rank-matched copy.
        Shape ext_shape(static_cast<size_t>(seq_rank + 1));
        Strides ext_strides(static_cast<size_t>(seq_rank + 1));
        ext_shape[0] = 1;
        ext_strides[0] = 0;
        for (int64_t d = 0; d < seq_rank; ++d) {
            ext_shape[static_cast<size_t>(d + 1)] =
                seq.shape[static_cast<size_t>(d)];
            ext_strides[static_cast<size_t>(d + 1)] =
                seq.strides[static_cast<size_t>(d)];
        }
        const ConstTensorView ext_seq =
            make_view(seq.data, seq.dtype, ext_shape, ext_strides);
        Shape src_origin(static_cast<size_t>(seq_rank + 1), 0);
        Shape dst_origin(static_cast<size_t>(seq_rank + 1), 0);
        dst_origin[0] = static_cast<int64_t>(i);
        Shape extents = seq.shape;
        Shape full_extents(static_cast<size_t>(seq_rank + 1), 0);
        full_extents[0] = 1;
        for (int64_t d = 0; d < seq_rank; ++d) {
            full_extents[static_cast<size_t>(d + 1)] =
                extents[static_cast<size_t>(d)];
        }
        st = copy_region(ext_seq, padded_out, src_origin, dst_origin,
                         full_extents);
        if (!st.ok()) return st;
    }

    if (desc != nullptr) {
        BatchDescriptor d;
        st = make_batch_descriptor(lengths, 1, d);
        if (!st.ok()) return st;
        int64_t width = 1;
        if (!trailing_product(padded_out.shape, 2, width)) {
            return Status::error(StatusCode::InvalidArgument,
                                 "pad_sequences: width overflow");
        }
        d.width = width;
        d.max_length = padded_out.shape[1];
        *desc = std::move(d);
    }
    return Status::success();
}

Status check_mask_view(const TensorView& mask, const char* who) {
    Status st = check_view(mask, who);
    if (!st.ok()) return st;
    switch (mask.dtype) {
        case DType::F32:
        case DType::I32:
        case DType::I8:
        case DType::U8:
            break;
        default:
            return Status::error(StatusCode::DTypeMismatch,
                                 std::string(who) +
                                     ": mask dtype must be f32/i32/i8/u8");
    }
    if (mask.rank() != 2) {
        return Status::error(StatusCode::InvalidArgument,
                             std::string(who) + ": mask must be rank 2");
    }
    return Status::success();
}

inline void write_mask_value(const TensorView& mask, int64_t r, int64_t c,
                             int64_t value) {
    const int64_t off = r * mask.strides[0] + c * mask.strides[1];
    switch (mask.dtype) {
        case DType::F32:
            mask.data_as<float>()[off] = static_cast<float>(value);
            break;
        case DType::I32:
            mask.data_as<int32_t>()[off] = static_cast<int32_t>(value);
            break;
        case DType::I8:
            mask.data_as<int8_t>()[off] = static_cast<int8_t>(value);
            break;
        case DType::U8:
            mask.data_as<uint8_t>()[off] = static_cast<uint8_t>(value);
            break;
        default:
            break;
    }
}

}  // namespace

Status make_batch_descriptor(const std::vector<int64_t>& lengths,
                             int64_t width, BatchDescriptor& out) {
    if (width < 0) {
        return Status::error(StatusCode::InvalidArgument,
                             "make_batch_descriptor: negative width");
    }
    BatchDescriptor d;
    d.batch_size = static_cast<int64_t>(lengths.size());
    d.width = width;
    d.lengths = lengths;
    d.offsets.resize(lengths.size() + 1, 0);
    int64_t total = 0;
    int64_t max_len = 0;
    for (size_t i = 0; i < lengths.size(); ++i) {
        if (lengths[i] < 0) {
            return Status::error(StatusCode::InvalidArgument,
                                 "make_batch_descriptor: negative length");
        }
        if (lengths[i] > max_len) max_len = lengths[i];
        if (total > std::numeric_limits<int64_t>::max() - lengths[i]) {
            return Status::error(StatusCode::InvalidArgument,
                                 "make_batch_descriptor: token total overflow");
        }
        total += lengths[i];
        d.offsets[i + 1] = total;
    }
    d.total_tokens = total;
    d.max_length = max_len;
    out = std::move(d);
    return Status::success();
}

Status concat_batches(const std::vector<ConstTensorView>& parts, int64_t axis,
                      const TensorView& out) {
    if (parts.empty()) {
        return Status::error(StatusCode::InvalidArgument,
                             "concat_batches: no input parts");
    }
    Status st = check_view(parts[0], "concat_batches.part");
    if (!st.ok()) return st;
    const int64_t rank = parts[0].rank();
    if (rank <= 0) {
        return Status::error(StatusCode::InvalidArgument,
                             "concat_batches: parts must have rank >= 1");
    }
    int64_t ax = axis;
    if (ax < 0) ax += rank;
    if (ax < 0 || ax >= rank) {
        return Status::error(StatusCode::InvalidArgument,
                             "concat_batches: axis out of range");
    }
    const DType dtype = parts[0].dtype;
    Shape out_shape = parts[0].shape;
    out_shape[static_cast<size_t>(ax)] = 0;
    for (size_t p = 0; p < parts.size(); ++p) {
        const ConstTensorView& v = parts[p];
        st = check_view(v, "concat_batches.part");
        if (!st.ok()) return st;
        if (v.dtype != dtype || v.rank() != rank) {
            return Status::error(StatusCode::ShapeMismatch,
                                 "concat_batches: part dtype/rank mismatch");
        }
        for (int64_t d = 0; d < rank; ++d) {
            if (d == ax) continue;
            if (v.shape[static_cast<size_t>(d)] !=
                out_shape[static_cast<size_t>(d)]) {
                return Status::error(StatusCode::ShapeMismatch,
                                     "concat_batches: non-axis dim mismatch");
            }
        }
        const int64_t cur = out_shape[static_cast<size_t>(ax)];
        const int64_t add = v.shape[static_cast<size_t>(ax)];
        if (cur > std::numeric_limits<int64_t>::max() - add) {
            return Status::error(StatusCode::InvalidArgument,
                                 "concat_batches: axis size overflow");
        }
        out_shape[static_cast<size_t>(ax)] = cur + add;
    }
    st = check_view(out, "concat_batches.out");
    if (!st.ok()) return st;
    if (out.dtype != dtype || out.shape != out_shape) {
        return Status::error(StatusCode::ShapeMismatch,
                             "concat_batches: out shape/dtype mismatch");
    }
    int64_t offset = 0;
    for (const auto& v : parts) {
        Shape src_origin(static_cast<size_t>(rank), 0);
        Shape dst_origin(static_cast<size_t>(rank), 0);
        dst_origin[static_cast<size_t>(ax)] = offset;
        st = copy_region(v, out, src_origin, dst_origin, v.shape);
        if (!st.ok()) return st;
        offset += v.shape[static_cast<size_t>(ax)];
    }
    return Status::success();
}

Status split_batch(const ConstTensorView& input, int64_t axis,
                   const std::vector<int64_t>& sizes,
                   const std::vector<TensorView>& outs) {
    Status st = check_view(input, "split_batch.input");
    if (!st.ok()) return st;
    const int64_t rank = input.rank();
    if (rank <= 0) {
        return Status::error(StatusCode::InvalidArgument,
                             "split_batch: input must have rank >= 1");
    }
    int64_t ax = axis;
    if (ax < 0) ax += rank;
    if (ax < 0 || ax >= rank) {
        return Status::error(StatusCode::InvalidArgument,
                             "split_batch: axis out of range");
    }
    if (outs.size() != sizes.size()) {
        return Status::error(StatusCode::InvalidArgument,
                             "split_batch: sizes/outs length mismatch");
    }
    int64_t total = 0;
    for (int64_t s : sizes) {
        if (s < 0) {
            return Status::error(StatusCode::InvalidArgument,
                                 "split_batch: negative size");
        }
        if (total > std::numeric_limits<int64_t>::max() - s) {
            return Status::error(StatusCode::InvalidArgument,
                                 "split_batch: size sum overflow");
        }
        total += s;
    }
    if (total != input.shape[static_cast<size_t>(ax)]) {
        return Status::error(StatusCode::ShapeMismatch,
                             "split_batch: sizes must sum to input axis size");
    }
    int64_t offset = 0;
    for (size_t i = 0; i < outs.size(); ++i) {
        const TensorView& o = outs[i];
        st = check_view(o, "split_batch.out");
        if (!st.ok()) return st;
        if (o.dtype != input.dtype || o.rank() != rank) {
            return Status::error(StatusCode::ShapeMismatch,
                                 "split_batch: out dtype/rank mismatch");
        }
        for (int64_t d = 0; d < rank; ++d) {
            const int64_t expected =
                d == ax ? sizes[i] : input.shape[static_cast<size_t>(d)];
            if (o.shape[static_cast<size_t>(d)] != expected) {
                return Status::error(StatusCode::ShapeMismatch,
                                     "split_batch: out shape mismatch");
            }
        }
        Shape src_origin(static_cast<size_t>(rank), 0);
        Shape dst_origin(static_cast<size_t>(rank), 0);
        src_origin[static_cast<size_t>(ax)] = offset;
        st = copy_region(input, o, src_origin, dst_origin, o.shape);
        if (!st.ok()) return st;
        offset += sizes[i];
    }
    return Status::success();
}

Status pad_sequences_f32(const std::vector<ConstTensorView>& sequences,
                         const TensorView& padded_out, float pad_value,
                         BatchDescriptor* desc) {
    return pad_impl(sequences, padded_out, false, pad_value, 0, desc);
}

Status pad_sequences_ids(const std::vector<ConstTensorView>& sequences,
                         const TensorView& padded_out, int64_t pad_id,
                         BatchDescriptor* desc) {
    return pad_impl(sequences, padded_out, true, 0.0f, pad_id, desc);
}

Status pack_sequences(const std::vector<ConstTensorView>& sequences,
                      const TensorView& packed_out, BatchDescriptor* desc) {
    Status st = check_view(packed_out, "pack_sequences.packed_out");
    if (!st.ok()) return st;
    if (packed_out.rank() < 1) {
        return Status::error(StatusCode::InvalidArgument,
                             "pack_sequences: packed_out must have rank >= 1");
    }
    std::vector<int64_t> lengths;
    lengths.reserve(sequences.size());
    int64_t sum_len = 0;
    const int64_t rank = packed_out.rank();
    for (const auto& seq : sequences) {
        st = check_view(seq, "pack_sequences.sequence");
        if (!st.ok()) return st;
        if (seq.rank() != rank || seq.dtype != packed_out.dtype) {
            return Status::error(StatusCode::ShapeMismatch,
                                 "pack_sequences: sequence rank/dtype mismatch");
        }
        for (int64_t d = 1; d < rank; ++d) {
            if (seq.shape[static_cast<size_t>(d)] !=
                packed_out.shape[static_cast<size_t>(d)]) {
                return Status::error(StatusCode::ShapeMismatch,
                                     "pack_sequences: trailing shape mismatch");
            }
        }
        const int64_t len = seq.shape[0];
        if (sum_len > std::numeric_limits<int64_t>::max() - len) {
            return Status::error(StatusCode::InvalidArgument,
                                 "pack_sequences: total length overflow");
        }
        sum_len += len;
        lengths.push_back(len);
    }
    if (sum_len != packed_out.shape[0]) {
        return Status::error(StatusCode::ShapeMismatch,
                             "pack_sequences: packed_out rows must equal sum of lengths");
    }
    int64_t offset = 0;
    for (const auto& seq : sequences) {
        Shape src_origin(static_cast<size_t>(rank), 0);
        Shape dst_origin(static_cast<size_t>(rank), 0);
        dst_origin[0] = offset;
        st = copy_region(seq, packed_out, src_origin, dst_origin, seq.shape);
        if (!st.ok()) return st;
        offset += seq.shape[0];
    }
    if (desc != nullptr) {
        int64_t width = 1;
        if (!trailing_product(packed_out.shape, 1, width)) {
            return Status::error(StatusCode::InvalidArgument,
                                 "pack_sequences: width overflow");
        }
        BatchDescriptor d;
        st = make_batch_descriptor(lengths, width, d);
        if (!st.ok()) return st;
        *desc = std::move(d);
    }
    return Status::success();
}

Status unpack_sequences(const ConstTensorView& packed,
                        const std::vector<int64_t>& lengths,
                        const std::vector<TensorView>& outs) {
    Status st = check_view(packed, "unpack_sequences.packed");
    if (!st.ok()) return st;
    if (packed.rank() < 1) {
        return Status::error(StatusCode::InvalidArgument,
                             "unpack_sequences: packed must have rank >= 1");
    }
    if (outs.size() != lengths.size()) {
        return Status::error(StatusCode::InvalidArgument,
                             "unpack_sequences: lengths/outs length mismatch");
    }
    const int64_t rank = packed.rank();
    int64_t total = 0;
    for (int64_t len : lengths) {
        if (len < 0) {
            return Status::error(StatusCode::InvalidArgument,
                                 "unpack_sequences: negative length");
        }
        if (total > std::numeric_limits<int64_t>::max() - len) {
            return Status::error(StatusCode::InvalidArgument,
                                 "unpack_sequences: length sum overflow");
        }
        total += len;
    }
    if (total != packed.shape[0]) {
        return Status::error(StatusCode::ShapeMismatch,
                             "unpack_sequences: sum of lengths must equal packed rows");
    }
    int64_t offset = 0;
    for (size_t i = 0; i < outs.size(); ++i) {
        const TensorView& o = outs[i];
        st = check_view(o, "unpack_sequences.out");
        if (!st.ok()) return st;
        if (o.dtype != packed.dtype || o.rank() != rank ||
            o.shape[0] != lengths[i]) {
            return Status::error(StatusCode::ShapeMismatch,
                                 "unpack_sequences: out dtype/rank/shape mismatch");
        }
        for (int64_t d = 1; d < rank; ++d) {
            if (o.shape[static_cast<size_t>(d)] !=
                packed.shape[static_cast<size_t>(d)]) {
                return Status::error(StatusCode::ShapeMismatch,
                                     "unpack_sequences: trailing shape mismatch");
            }
        }
        Shape src_origin(static_cast<size_t>(rank), 0);
        Shape dst_origin(static_cast<size_t>(rank), 0);
        src_origin[0] = offset;
        st = copy_region(packed, o, src_origin, dst_origin, o.shape);
        if (!st.ok()) return st;
        offset += lengths[i];
    }
    return Status::success();
}

Status build_padding_mask(const std::vector<int64_t>& lengths,
                          int64_t max_length, const TensorView& mask_out) {
    if (max_length < 0) {
        return Status::error(StatusCode::InvalidArgument,
                             "build_padding_mask: negative max_length");
    }
    Status st = check_mask_view(mask_out, "build_padding_mask.mask_out");
    if (!st.ok()) return st;
    if (mask_out.shape[0] != static_cast<int64_t>(lengths.size()) ||
        mask_out.shape[1] != max_length) {
        return Status::error(StatusCode::ShapeMismatch,
                             "build_padding_mask: mask shape must be [B, max_length]");
    }
    for (int64_t len : lengths) {
        if (len < 0 || len > max_length) {
            return Status::error(StatusCode::InvalidArgument,
                                 "build_padding_mask: length out of range");
        }
    }
    for (size_t b = 0; b < lengths.size(); ++b) {
        for (int64_t t = 0; t < max_length; ++t) {
            write_mask_value(mask_out, static_cast<int64_t>(b), t,
                             t < lengths[b] ? 1 : 0);
        }
    }
    return Status::success();
}

Status build_causal_mask(int64_t length, const TensorView& mask_out) {
    if (length < 0) {
        return Status::error(StatusCode::InvalidArgument,
                             "build_causal_mask: negative length");
    }
    Status st = check_mask_view(mask_out, "build_causal_mask.mask_out");
    if (!st.ok()) return st;
    if (mask_out.shape[0] != length || mask_out.shape[1] != length) {
        return Status::error(StatusCode::ShapeMismatch,
                             "build_causal_mask: mask shape must be [length, length]");
    }
    for (int64_t r = 0; r < length; ++r) {
        for (int64_t c = 0; c < length; ++c) {
            write_mask_value(mask_out, r, c, c <= r ? 1 : 0);
        }
    }
    return Status::success();
}

Status build_causal_additive_mask(int64_t length, const TensorView& mask_out,
                                  float neg_inf) {
    if (length < 0) {
        return Status::error(StatusCode::InvalidArgument,
                             "build_causal_additive_mask: negative length");
    }
    Status st = check_view(mask_out, "build_causal_additive_mask.mask_out");
    if (!st.ok()) return st;
    if (mask_out.dtype != DType::F32 || mask_out.rank() != 2 ||
        mask_out.shape[0] != length || mask_out.shape[1] != length) {
        return Status::error(StatusCode::ShapeMismatch,
                             "build_causal_additive_mask: mask must be f32 [length, length]");
    }
    float* p = mask_out.data_as<float>();
    const int64_t rs = mask_out.strides[0];
    const int64_t cs = mask_out.strides[1];
    for (int64_t r = 0; r < length; ++r) {
        for (int64_t c = 0; c < length; ++c) {
            p[r * rs + c * cs] = c <= r ? 0.0f : neg_inf;
        }
    }
    return Status::success();
}

}  // namespace dense
}  // namespace qwan
