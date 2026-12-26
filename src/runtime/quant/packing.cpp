#include "packing.hpp"

#include <cstring>
#include <limits>

namespace qwan {
namespace quant {
namespace {

uint8_t code_bits_of(const CodecSpec& spec) {
    switch (spec.codec) {
        case CodecId::Int2: return 2;
        case CodecId::Int3: return 3;
        case CodecId::Int4: return 4;
        case CodecId::Int8: return 8;
        case CodecId::BlockFp: return spec.block_fp.mantissa_bits;
    }
    return 0;
}

int64_t row_stride_of(const CodecSpec& spec, int64_t cols) {
    if (cols <= 0) return 0;
    const uint8_t bits = code_bits_of(spec);
    int64_t total_bits = 0;
    if (!checked_mul_i64(cols, bits, total_bits)) return -1;
    int64_t bytes = (total_bits + 7) / 8;
    int64_t aligned = 0;
    if (!align_up_i64(bytes, kPackedRowAlign, aligned)) return -1;
    return aligned;
}

int64_t slot_index(WeightLayout layout, int64_t row, int64_t col, int64_t cols) {
    if (layout == WeightLayout::Sequential) {
        return row * cols + col;
    }
    const int64_t col_blocks = ceil_div_i64(cols, 8);
    if (layout == WeightLayout::Interleaved) {
        return ((row / 4) * col_blocks + (col / 8)) * 32 +
               (col % 8) * 4 + (row % 4);
    }
    return ((row / 8) * col_blocks + (col / 8)) * 64 +
           (row % 8) * 8 + (col % 8);
}

}  // namespace

Status packed_slot_count(const CodecSpec& spec, int64_t rows, int64_t cols,
                         WeightLayout layout, int64_t& out_slots) {
    Status s = validate_codec_spec(spec);
    if (!s.ok()) return s;
    if (rows < 0 || cols < 0) {
        return Status::error(StatusCode::InvalidArgument, "negative weight shape");
    }
    if (layout == WeightLayout::Sequential) {
        if (!checked_mul_i64(rows, cols, out_slots)) {
            return Status::error(StatusCode::Overflow, "slot count overflow");
        }
        return Status::success();
    }
    int64_t ar = 0;
    int64_t ac = 0;
    if (layout == WeightLayout::Interleaved) {
        if (!align_up_i64(rows, 4, ar) || !align_up_i64(cols, 8, ac)) {
            return Status::error(StatusCode::Overflow, "layout alignment overflow");
        }
    } else if (layout == WeightLayout::Tiled) {
        if (!align_up_i64(rows, 8, ar) || !align_up_i64(cols, 8, ac)) {
            return Status::error(StatusCode::Overflow, "layout alignment overflow");
        }
    } else {
        return Status::error(StatusCode::InvalidLayout, "unknown weight layout");
    }
    if (!checked_mul_i64(ar, ac, out_slots)) {
        return Status::error(StatusCode::Overflow, "slot count overflow");
    }
    return Status::success();
}

Status validate_packed_weight(const PackedWeight& w) {
    TensorLayout layout;
    Status s = compute_tensor_layout(w.spec, w.rows, w.cols, layout);
    if (!s.ok()) return s;
    int64_t need_payload = 0;
    s = layout_payload_bytes(w.spec, w.rows, w.cols, w.layout, need_payload);
    if (!s.ok()) return s;
    if (w.payload.size() != static_cast<size_t>(need_payload)) {
        return Status::error(StatusCode::BufferTooSmall,
                             "packed payload size does not match layout");
    }
    if (w.scales.size() != static_cast<size_t>(layout.scale_bytes)) {
        return Status::error(StatusCode::BufferTooSmall,
                             "packed scale size does not match layout");
    }
    if (w.zero_points.size() != static_cast<size_t>(layout.zero_point_bytes)) {
        return Status::error(StatusCode::BufferTooSmall,
                             "packed zero-point size does not match layout");
    }
    return Status::success();
}

Status pack_weight(const QuantizedTensor& src, WeightLayout layout,
                   PackedWeight& out, int64_t* padding_slots) {
    QuantizedMatrixRef ref = make_ref(src);
    Status s = validate_ref(ref);
    if (!s.ok()) return s;
    if (layout != WeightLayout::Sequential &&
        layout != WeightLayout::Interleaved &&
        layout != WeightLayout::Tiled) {
        return Status::error(StatusCode::InvalidLayout, "unknown weight layout");
    }
    int64_t payload_bytes = 0;
    s = layout_payload_bytes(src.spec, src.rows, src.cols, layout, payload_bytes);
    if (!s.ok()) return s;
    int64_t slots = 0;
    s = packed_slot_count(src.spec, src.rows, src.cols, layout, slots);
    if (!s.ok()) return s;

    out.spec = src.spec;
    out.rows = src.rows;
    out.cols = src.cols;
    out.layout = layout;
    out.scales = src.scales;
    out.zero_points = src.zero_points;
    out.payload.assign(static_cast<size_t>(payload_bytes), 0);

    if (layout == WeightLayout::Sequential) {
        // Canonical byte-for-byte copy preserves row padding bits.
        if (!src.payload.empty()) {
            std::memcpy(out.payload.data(), src.payload.data(), src.payload.size());
        }
        if (padding_slots != nullptr) *padding_slots = 0;
        return Status::success();
    }

    int64_t logical = 0;
    if (!checked_mul_i64(src.rows, src.cols, logical)) {
        return Status::error(StatusCode::Overflow, "element count overflow");
    }
    if (padding_slots != nullptr) {
        *padding_slots = slots > logical ? (slots - logical) : 0;
    }
    if (src.rows == 0 || src.cols == 0) return Status::success();

    const uint8_t bits = code_bits_of(src.spec);
    const int64_t stride = row_stride_of(src.spec, src.cols);
    if (stride < 0) {
        return Status::error(StatusCode::Overflow, "row payload stride overflow");
    }
    for (int64_t r = 0; r < src.rows; ++r) {
        const uint8_t* rowp = src.payload.data() + static_cast<size_t>(r * stride);
        for (int64_t c = 0; c < src.cols; ++c) {
            const uint32_t raw = read_packed_bits(
                rowp, static_cast<uint64_t>(c) * bits, bits);
            const int64_t slot = slot_index(layout, r, c, src.cols);
            write_packed_bits(out.payload.data(),
                              static_cast<uint64_t>(slot) * bits, bits, raw);
        }
    }
    return Status::success();
}

Status unpack_weight(const PackedWeight& src, QuantizedTensor& out) {
    Status s = validate_packed_weight(src);
    if (!s.ok()) return s;
    TensorLayout layout;
    s = compute_tensor_layout(src.spec, src.rows, src.cols, layout);
    if (!s.ok()) return s;
    out.spec = src.spec;
    out.rows = src.rows;
    out.cols = src.cols;
    out.scales = src.scales;
    out.zero_points = src.zero_points;
    out.payload.assign(static_cast<size_t>(layout.payload_bytes), 0);

    if (src.layout == WeightLayout::Sequential) {
        if (!src.payload.empty()) {
            std::memcpy(out.payload.data(), src.payload.data(), src.payload.size());
        }
        return Status::success();
    }

    if (src.rows == 0 || src.cols == 0) return Status::success();
    const uint8_t bits = code_bits_of(src.spec);
    const int64_t stride = row_stride_of(src.spec, src.cols);
    if (stride < 0) {
        return Status::error(StatusCode::Overflow, "row payload stride overflow");
    }
    for (int64_t r = 0; r < src.rows; ++r) {
        uint8_t* rowp = out.payload.data() + static_cast<size_t>(r * stride);
        for (int64_t c = 0; c < src.cols; ++c) {
            const int64_t slot = slot_index(src.layout, r, c, src.cols);
            const uint32_t raw = read_packed_bits(
                src.payload.data(), static_cast<uint64_t>(slot) * bits, bits);
            write_packed_bits(rowp, static_cast<uint64_t>(c) * bits, bits, raw);
        }
    }
    return Status::success();
}

Status convert_weight_layout(const PackedWeight& src, WeightLayout target,
                             PackedWeight& out) {
    Status s = validate_packed_weight(src);
    if (!s.ok()) return s;
    QuantizedTensor canonical;
    s = unpack_weight(src, canonical);
    if (!s.ok()) return s;
    return pack_weight(canonical, target, out, nullptr);
}

QuantizedMatrixRef make_ref(const PackedWeight& w) {
    QuantizedMatrixRef ref;
    ref.spec = w.spec;
    ref.rows = w.rows;
    ref.cols = w.cols;
    ref.layout = w.layout;
    ref.payload = w.payload.data();
    ref.payload_size = w.payload.size();
    ref.scales = w.scales.data();
    ref.scales_size = w.scales.size();
    ref.zero_points = w.zero_points.data();
    ref.zero_points_size = w.zero_points.size();
    return ref;
}

}  // namespace quant
}  // namespace qwan
