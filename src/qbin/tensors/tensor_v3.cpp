#include "tensor_v3.hpp"

#include <algorithm>
#include <cmath>
#include <cstring>
#include <limits>
#include <set>

namespace qbin {
namespace tensors {
namespace v3 {

// ---------------------------------------------------------------------------
// Descriptor serialization (256 bytes, qbin-v3.md section 11.1)
// ---------------------------------------------------------------------------

void encode_tensor_desc_v3(const TensorDescV3& d, uint8_t* rec) noexcept {
    std::memset(rec, 0, kTensorDescSizeV3);
    wr32(rec + 0, d.name_str);
    wr16(rec + 4, d.dtype);
    wr16(rec + 6, d.layout);
    rec[8] = d.rank;
    rec[9] = d.quant_scheme;
    rec[10] = d.quant_axis;
    rec[11] = d.storage_flags;
    wr32(rec + 12, d.quant_group_size);
    rec[16] = d.scale_format;
    rec[17] = d.zero_format;
    wr16(rec + 18, d.codec_flags);
    wr32(rec + 20, d.tensor_id);
    wr32(rec + 24, d.data_section);
    wr32(rec + 28, d.scales_section);
    wr32(rec + 32, d.zero_points_section);
    wr32(rec + 36, d.sparse_entry);
    for (int i = 0; i < 8; ++i) wr64(rec + 40 + i * 8, d.dims[i]);
    wr64(rec + 104, d.data_offset);
    wr64(rec + 112, d.data_size);
    wr64(rec + 120, d.scales_offset);
    wr64(rec + 128, d.scales_size);
    wr64(rec + 136, d.zero_points_offset);
    wr64(rec + 144, d.zero_points_size);
    wr64(rec + 152, d.storage_stride);
    wr32(rec + 160, d.bandwidth_class);
    wr32(rec + 164, d.prefetch_priority);
    wr32(rec + 168, d.min_chunk_bytes);
    wr32(rec + 172, d.max_chunk_bytes);
    wr64(rec + 176, d.stream_order);
    wr32(rec + 184, d.data_crc32c);
    wr32(rec + 188, d.scales_crc32c);
    wr32(rec + 192, d.zp_crc32c);
    wr32(rec + 196, d.expert_id);
    wr32(rec + 200, d.moe_layer_id);
    // bytes 204..255 reserved, zero.
}

bool decode_tensor_desc_v3(const uint8_t* rec, TensorDescV3& d) noexcept {
    if (!rec) return false;
    for (int i = 204; i < 256; ++i) {
        if (rec[i] != 0) return false;
    }
    if (rd32(rec + 204) != 0) return false;
    d = TensorDescV3();
    d.name_str = rd32(rec + 0);
    d.dtype = rd16(rec + 4);
    d.layout = rd16(rec + 6);
    d.rank = rec[8];
    d.quant_scheme = rec[9];
    d.quant_axis = rec[10];
    d.storage_flags = rec[11];
    d.quant_group_size = rd32(rec + 12);
    d.scale_format = rec[16];
    d.zero_format = rec[17];
    d.codec_flags = rd16(rec + 18);
    d.tensor_id = rd32(rec + 20);
    d.data_section = rd32(rec + 24);
    d.scales_section = rd32(rec + 28);
    d.zero_points_section = rd32(rec + 32);
    d.sparse_entry = rd32(rec + 36);
    for (int i = 0; i < 8; ++i) d.dims[i] = rd64(rec + 40 + i * 8);
    d.data_offset = rd64(rec + 104);
    d.data_size = rd64(rec + 112);
    d.scales_offset = rd64(rec + 120);
    d.scales_size = rd64(rec + 128);
    d.zero_points_offset = rd64(rec + 136);
    d.zero_points_size = rd64(rec + 144);
    d.storage_stride = rd64(rec + 152);
    d.bandwidth_class = rd32(rec + 160);
    d.prefetch_priority = rd32(rec + 164);
    d.min_chunk_bytes = rd32(rec + 168);
    d.max_chunk_bytes = rd32(rec + 172);
    d.stream_order = rd64(rec + 176);
    d.data_crc32c = rd32(rec + 184);
    d.scales_crc32c = rd32(rec + 188);
    d.zp_crc32c = rd32(rec + 192);
    d.expert_id = rd32(rec + 196);
    d.moe_layer_id = rd32(rec + 200);
    return true;
}

// ---------------------------------------------------------------------------
// Dtype byte accounting and layout formulas (section 11.3 / 11.5)
// ---------------------------------------------------------------------------

int32_t dtype_qmin(uint16_t dtype) noexcept {
    switch (dtype) {
        case static_cast<uint16_t>(DTypeCode::kI2): return -2;
        case static_cast<uint16_t>(DTypeCode::kI3): return -4;
        case static_cast<uint16_t>(DTypeCode::kI4): return -8;
        case static_cast<uint16_t>(DTypeCode::kI8): return -128;
        case static_cast<uint16_t>(DTypeCode::kI16): return -32768;
        default: return 0;
    }
}

int32_t dtype_qmax(uint16_t dtype) noexcept {
    switch (dtype) {
        case static_cast<uint16_t>(DTypeCode::kI2): return 1;
        case static_cast<uint16_t>(DTypeCode::kI3): return 3;
        case static_cast<uint16_t>(DTypeCode::kI4): return 7;
        case static_cast<uint16_t>(DTypeCode::kI8): return 127;
        case static_cast<uint16_t>(DTypeCode::kI16): return 32767;
        default: return 0;
    }
}

uint64_t dtype_element_bytes(uint16_t dtype, uint64_t elems, bool& ok) noexcept {
    ok = false;
    uint32_t bits = 0;
    bool is_float = false, is_signed = false;
    const char* name = nullptr;
    if (!dtype_info(dtype, bits, is_float, is_signed, name)) return 0;
    ok = true;
    uint64_t out = 0;
    switch (bits) {
        case 2:
            if (!checked_add(elems, 3, out)) { ok = false; return 0; }
            return out / 4;
        case 3: {
            uint64_t prod = 0;
            if (!checked_mul(elems, 3, prod) || !checked_add(prod, 7, out)) {
                ok = false;
                return 0;
            }
            return out / 8;
        }
        case 4:
            if (!checked_add(elems, 1, out)) { ok = false; return 0; }
            return out / 2;
        case 8:
            return elems;
        case 16:
            if (!checked_mul(elems, 2, out)) { ok = false; return 0; }
            return out;
        case 32:
            if (!checked_mul(elems, 4, out)) { ok = false; return 0; }
            return out;
        case 64:
            if (!checked_mul(elems, 8, out)) { ok = false; return 0; }
            return out;
        default:
            ok = false;
            return 0;
    }
}

uint64_t dtype_numel_from_dims(const uint64_t* dims, uint8_t rank, bool& ok) noexcept {
    ok = false;
    if (!dims || rank < 1 || rank > 8) return 0;
    uint64_t total = 1;
    for (uint8_t i = 0; i < rank; ++i) {
        if (dims[i] == 0) return 0;
        if (!checked_mul(total, dims[i], total)) return 0;
    }
    ok = true;
    return total;
}

bool scale_width_for_format(uint8_t fmt, uint32_t& width) noexcept {
    switch (fmt) {
        case scale_format::kF32: width = 4; return true;
        case scale_format::kF16: width = 2; return true;
        case scale_format::kE8M0: width = 1; return true;
        default: return false;
    }
}

bool zero_width_for_format(uint8_t fmt, uint32_t& width) noexcept {
    switch (fmt) {
        case zero_format::kI8: width = 1; return true;
        case zero_format::kI16: width = 2; return true;
        case zero_format::kI32: width = 4; return true;
        case zero_format::kF16: width = 2; return true;
        default: return false;
    }
}

V3Status compute_tensor_layout(const TensorDescV3& d, TensorLayoutV3& out,
                               uint32_t payload_version) {
    out = TensorLayoutV3();
    if (payload_version != 1 && payload_version != 2)
        return V3Status::error("bad_tensor", "unsupported tensor payload version");
    uint32_t bits = 0;
    bool is_float = false, is_signed = false;
    const char* dname = nullptr;
    if (!dtype_info(d.dtype, bits, is_float, is_signed, dname))
        return V3Status::error("bad_tensor", "invalid tensor dtype code");
    if (d.rank < 1 || d.rank > 8)
        return V3Status::error("bad_tensor", "tensor rank must be 1..8");
    for (uint8_t i = 0; i < 8; ++i) {
        if (i < d.rank && d.dims[i] == 0)
            return V3Status::error("bad_tensor", "tensor dimension must be > 0");
        if (i >= d.rank && d.dims[i] != 0)
            return V3Status::error("bad_tensor", "unused dims must be zero");
    }
    bool ok = false;
    const uint64_t elems = dtype_numel_from_dims(d.dims, d.rank, ok);
    if (!ok || elems == 0 || elems > kMaxTensorElements)
        return V3Status::error("bad_tensor", "element count overflow or exceeds 2^48");
    if (d.layout > 1)
        return V3Status::error("bad_tensor", "layout must be 0 or 1");

    out.bits = bits;
    out.elems = elems;
    out.row_elems = d.dims[d.rank - 1];
    out.rows = elems / out.row_elems;

    if (d.storage_stride != 0) {
        if (d.layout != 0 || d.rank < 2)
            return V3Status::error("bad_tensor", "storage_stride requires row-major rank >= 2");
        if ((d.storage_stride % 64) != 0)
            return V3Status::error("bad_tensor", "storage_stride must be a multiple of 64");
        bool row_ok = false;
        const uint64_t row_bytes = dtype_element_bytes(d.dtype, out.row_elems, row_ok);
        if (!row_ok || d.storage_stride < row_bytes)
            return V3Status::error("bad_tensor", "storage_stride smaller than packed row");
        if (!checked_mul(out.rows, d.storage_stride, out.data_size))
            return V3Status::error("bad_tensor", "strided data_size overflow");
    } else {
        out.data_size = dtype_element_bytes(d.dtype, elems, ok);
        if (!ok) return V3Status::error("bad_tensor", "data_size overflow");
    }

    if (d.quant_scheme > quant_scheme::kMaxValid)
        return V3Status::error("bad_quant", "invalid quantization scheme");

    if (d.quant_scheme == quant_scheme::kNone) {
        out.has_scales = false;
        out.has_zero_points = false;
        out.scale_count = 0;
        out.zero_count = 0;
        out.scales_size = 0;
        out.zero_points_size = 0;
        out.scale_width = 0;
        out.zero_width = 0;
        return V3Status::ok();
    }

    // Integer storage dtypes allowed for quantization schemes 1..8.
    const uint16_t dt = d.dtype;
    const bool int_ok_4 = dt == static_cast<uint16_t>(DTypeCode::kI2) ||
                          dt == static_cast<uint16_t>(DTypeCode::kI3) ||
                          dt == static_cast<uint16_t>(DTypeCode::kI4) ||
                          dt == static_cast<uint16_t>(DTypeCode::kI8) ||
                          dt == static_cast<uint16_t>(DTypeCode::kI16);
    const bool int_ok_5 = dt == static_cast<uint16_t>(DTypeCode::kI8) ||
                          dt == static_cast<uint16_t>(DTypeCode::kI16);
    if (d.quant_scheme == quant_scheme::kBlockFp) {
        if (!int_ok_5)
            return V3Status::error("bad_quant", "block_fp requires i8 or i16 storage");
    } else if (!int_ok_4) {
        return V3Status::error("bad_quant", "quantized scheme requires integer storage dtype");
    }

    uint32_t scale_width = 0;
    if (!scale_width_for_format(d.scale_format, scale_width))
        return V3Status::error("bad_quant", "invalid scale_format");
    if (d.scale_format == scale_format::kE8M0 &&
        d.quant_scheme != quant_scheme::kBlockFp)
        return V3Status::error("bad_quant", "e8m0 scales only valid for block_fp");
    out.scale_width = scale_width;

    out.has_zero_points = false;
    const bool zp_required = d.quant_scheme >= quant_scheme::kPerTensorAffine &&
                             d.quant_scheme <= quant_scheme::kPerExpertAffine;
    if (zp_required) {
        if (d.zero_format < zero_format::kI8 || d.zero_format > zero_format::kI32)
            return V3Status::error("bad_quant", "affine scheme requires i8/i16/i32 zero_format");
        out.has_zero_points = true;
    } else if (d.quant_scheme == quant_scheme::kBlockFp) {
        if (d.zero_format == zero_format::kNone) {
            out.has_zero_points = false;
        } else if (d.zero_format >= zero_format::kI8 &&
                   d.zero_format <= zero_format::kI32) {
            out.has_zero_points = true;
        } else {
            return V3Status::error("bad_quant", "invalid block_fp zero_format");
        }
    } else {
        if (d.zero_format != zero_format::kNone)
            return V3Status::error("bad_quant", "symmetric scheme must not carry zero points");
        out.has_zero_points = false;
    }

    if (out.has_zero_points) {
        uint32_t zw = 0;
        if (!zero_width_for_format(d.zero_format, zw))
            return V3Status::error("bad_quant", "invalid zero_format");
        out.zero_width = zw;
    }

    const uint32_t gs = d.quant_group_size;
    switch (d.quant_scheme) {
        case quant_scheme::kPerTensorAffine:
        case quant_scheme::kPerTensorSymmetric:
            if (d.quant_axis != 0)
                return V3Status::error("bad_quant", "per-tensor axis must be 0");
            if (gs != 0)
                return V3Status::error("bad_quant", "per-tensor group size must be 0");
            out.scale_count = 1;
            break;
        case quant_scheme::kPerChannelAffine:
        case quant_scheme::kPerChannelSymmetric:
            if (d.quant_axis >= d.rank)
                return V3Status::error("bad_quant", "per-channel axis out of range");
            if (gs != 0)
                return V3Status::error("bad_quant", "per-channel group size must be 0");
            out.scale_count = d.dims[d.quant_axis];
            break;
        case quant_scheme::kPerExpertAffine:
            if (d.quant_axis != 0)
                return V3Status::error("bad_quant", "per-expert axis must be 0");
            if (gs != 0)
                return V3Status::error("bad_quant", "per-expert group size must be 0");
            out.scale_count = d.dims[0];
            break;
        case quant_scheme::kPerGroupAffine:
        case quant_scheme::kBlockFp:
        case quant_scheme::kPerGroupSymmetric: {
            if (d.quant_axis != static_cast<uint8_t>(d.rank - 1))
                return V3Status::error("bad_quant", "per-group axis must equal rank-1");
            if (!is_power_of_two(gs))
                return V3Status::error("bad_quant", "quant_group_size must be a power of two");
            if (payload_version == 1) {
                if (gs < 16 || gs > 1024)
                    return V3Status::error("bad_quant", "v2 group size must be 16..1024");
            } else {
                if (gs < 2 || gs > 4096)
                    return V3Status::error("bad_quant", "group size must be 2..4096");
            }
            const uint64_t cols = out.row_elems;
            out.groups_per_row = (cols + gs - 1) / gs;
            if (payload_version == 1) {
                // v2 compatibility count rule (qbin-v2.md section 13.1).
                out.scale_count = out.groups_per_row;
            } else {
                if (!checked_mul(out.rows, out.groups_per_row, out.scale_count))
                    return V3Status::error("bad_quant", "group count overflow");
            }
            break;
        }
        default:
            return V3Status::error("bad_quant", "unsupported quantization scheme");
    }
    if (out.scale_count == 0)
        return V3Status::error("bad_quant", "zero scale count");
    out.has_scales = true;
    out.zero_count = out.has_zero_points ? out.scale_count : 0;
    if (!checked_mul(out.scale_count, out.scale_width, out.scales_size))
        return V3Status::error("bad_quant", "scales_size overflow");
    if (out.has_zero_points) {
        if (!checked_mul(out.zero_count, out.zero_width, out.zero_points_size))
            return V3Status::error("bad_quant", "zero_points_size overflow");
    }
    return V3Status::ok();
}

// ---------------------------------------------------------------------------
// Descriptor validation (section 11.4 / 11.6)
// ---------------------------------------------------------------------------

V3Status validate_tensor_descriptor(const TensorDescV3& d, uint32_t payload_version,
                                    bool check_data_size) {
    TensorLayoutV3 layout;
    V3Status st = compute_tensor_layout(d, layout, payload_version);
    if (!st) return st;

    if (d.name_str == 0)
        return V3Status::error("bad_tensor", "tensor name string ID must be non-empty");
    if (d.codec_flags & ~codec_flag::kKnownMask)
        return V3Status::error("bad_codec", "reserved codec_flags bit set");
    if (d.quant_axis > 7 && d.quant_scheme == quant_scheme::kNone)
        return V3Status::error("bad_quant", "quant_axis out of range");

    const uint8_t sf = d.quant_scheme;
    const bool symmetric = sf >= quant_scheme::kPerGroupSymmetric && sf <= quant_scheme::kPerTensorSymmetric;
    const bool affine = sf >= quant_scheme::kPerTensorAffine && sf <= quant_scheme::kPerExpertAffine;
    if (sf == quant_scheme::kNone) {
        if (d.quant_axis != 0)
            return V3Status::error("bad_quant", "axis must be 0 for scheme none");
        if (d.scale_format != 0 || d.zero_format != 0 || d.quant_group_size != 0)
            return V3Status::error("bad_quant", "scheme none must not carry quant metadata");
        if (d.codec_flags & 0x000Fu)
            return V3Status::error("bad_codec", "scheme none has quant codec flags");
        const bool raw_int = (d.codec_flags & codec_flag::kRawInteger) != 0;
        uint32_t bits = 0; bool isf = false, iss = false; const char* nm = nullptr;
        dtype_info(d.dtype, bits, isf, iss, nm);
        if (raw_int && isf)
            return V3Status::error("bad_codec", "raw_integer only valid for integer dtypes");
    } else {
        if (d.quant_group_size == 0 && (sf == quant_scheme::kPerGroupAffine ||
                                        sf == quant_scheme::kBlockFp ||
                                        sf == quant_scheme::kPerGroupSymmetric))
            return V3Status::error("bad_quant", "per-group scheme needs group size");
        if (d.quant_group_size != 0 && !(sf == quant_scheme::kPerGroupAffine ||
                                         sf == quant_scheme::kBlockFp ||
                                         sf == quant_scheme::kPerGroupSymmetric))
            return V3Status::error("bad_quant", "group size only valid for group schemes");
        const bool sym_bit = (d.codec_flags & codec_flag::kSymmetric) != 0;
        const bool block_bit = (d.codec_flags & codec_flag::kBlockFp) != 0;
        const bool expert_bit = (d.codec_flags & codec_flag::kPerExpert) != 0;
        const bool raw_bit = (d.codec_flags & codec_flag::kRawInteger) != 0;
        if (raw_bit)
            return V3Status::error("bad_codec", "raw_integer only valid for scheme none");
        if (symmetric != sym_bit)
            return V3Status::error("bad_codec", "symmetric codec flag mismatch");
        if ((sf == quant_scheme::kBlockFp) != block_bit)
            return V3Status::error("bad_codec", "block_fp codec flag mismatch");
        if ((sf == quant_scheme::kPerExpertAffine) != expert_bit)
            return V3Status::error("bad_codec", "per_expert codec flag mismatch");
        if (payload_version == 1) {
            if (d.scale_format != scale_format::kF32)
                return V3Status::error("bad_quant", "v2 scales must be f32");
            if (d.zero_format != zero_format::kI32)
                return V3Status::error("bad_quant", "v2 zero points must be i32");
            if (sf > quant_scheme::kPerGroupAffine)
                return V3Status::error("bad_quant", "v2 only supports affine schemes 1..3");
        }
    }

    // Zero-point presence consistency with storage_flags bit2.
    const bool flag_zp = (d.storage_flags & storage_flag::kHasZeroPoints) != 0;
    if (flag_zp != layout.has_zero_points)
        return V3Status::error("bad_quant", "has_zero_points flag disagrees with scheme");
    if (!layout.has_scales) {
        if (d.scales_offset != 0 || d.scales_size != 0 || d.scales_section != 0)
            return V3Status::error("bad_quant", "scales present for unquantized tensor");
    } else {
        if (d.scales_size != layout.scales_size)
            return V3Status::error("bad_quant", "scales_size mismatch");
        if (d.scales_offset == 0 || (d.scales_offset % 64) != 0)
            return V3Status::error("bad_quant", "scales_offset must be 64-byte aligned nonzero");
        if (d.scales_section == 0)
            return V3Status::error("bad_quant", "scales_section must be nonzero");
        uint64_t end = 0;
        if (!checked_add(d.scales_offset, d.scales_size, end))
            return V3Status::error("bad_quant", "scales region overflow");
    }
    if (!layout.has_zero_points) {
        if (d.zero_points_offset != 0 || d.zero_points_size != 0 ||
            d.zero_points_section != 0)
            return V3Status::error("bad_quant", "zero points present for scheme without them");
    } else {
        if (d.zero_points_size != layout.zero_points_size)
            return V3Status::error("bad_quant", "zero_points_size mismatch");
        if (d.zero_points_offset == 0 || (d.zero_points_offset % 64) != 0)
            return V3Status::error("bad_quant", "zero_points_offset must be 64-byte aligned nonzero");
        if (d.zero_points_section == 0)
            return V3Status::error("bad_quant", "zero_points_section must be nonzero");
        uint64_t end = 0;
        if (!checked_add(d.zero_points_offset, d.zero_points_size, end))
            return V3Status::error("bad_quant", "zero-point region overflow");
    }

    const bool sparse = (d.storage_flags & storage_flag::kSparseView) != 0;
    if (sparse) {
        if (d.sparse_entry == 0xFFFFFFFFu)
            return V3Status::error("bad_sparse", "sparse_view requires a sparse_entry index");
    } else if (d.sparse_entry != 0xFFFFFFFFu) {
        return V3Status::error("bad_sparse", "sparse_entry must be UINT32_MAX when not sparse");
    }

    const bool tied = (d.storage_flags & storage_flag::kTied) != 0;
    if (tied) {
        if (d.data_section != 0 || d.data_size != 0 || d.data_offset != 0 ||
            d.sparse_entry != 0xFFFFFFFFu)
            return V3Status::error("bad_tensor", "tied descriptor must have empty data and no sparse ref");
    }

    const bool moe = (d.storage_flags & storage_flag::kMoeWeight) != 0;
    if (moe) {
        if (d.expert_id == 0xFFFFFFFFu || d.moe_layer_id == 0xFFFFFFFFu)
            return V3Status::error("bad_moe", "moe_weight requires expert_id and moe_layer_id");
    } else {
        if (d.expert_id != 0xFFFFFFFFu || d.moe_layer_id != 0xFFFFFFFFu)
            return V3Status::error("bad_moe", "expert/moe_layer IDs must be UINT32_MAX without moe_weight");
    }
    if (d.expert_id != 0xFFFFFFFFu &&
        !(d.storage_flags & storage_flag::kMoeWeight))
        return V3Status::error("bad_moe", "expert_id set without moe_weight flag");

    if (d.bandwidth_class > 31)
        return V3Status::error("bad_bandwidth", "bandwidth_class must be 0..31");
    if ((d.min_chunk_bytes % 64) != 0 || (d.max_chunk_bytes % 64) != 0)
        return V3Status::error("bad_streaming", "chunk sizes must be multiples of 64");
    if (d.min_chunk_bytes > 0 && d.max_chunk_bytes > 0 &&
        d.min_chunk_bytes > d.max_chunk_bytes)
        return V3Status::error("bad_streaming", "min_chunk_bytes > max_chunk_bytes");

    const bool row_pad_flag = (d.codec_flags & codec_flag::kRowStridePadded) != 0;
    if ((d.storage_stride != 0) != row_pad_flag)
        return V3Status::error("bad_codec", "row_stride_padded flag must match storage_stride");

    if (check_data_size) {
        if (sparse && d.data_section == 0) {
            if (d.data_size != 0 || d.data_offset != 0)
                return V3Status::error("bad_sparse", "sparse descriptor without data section must have zero data region");
        } else {
            if (d.data_size != layout.data_size)
                return V3Status::error("bad_tensor", "data_size mismatch");
            if (d.data_size > 0 && d.data_section == 0)
                return V3Status::error("bad_tensor", "non-empty data requires data_section");
            if (d.data_size == 0 && d.data_section != 0)
                return V3Status::error("bad_tensor", "empty data must have data_section 0");
            if ((d.data_offset % 64) != 0)
                return V3Status::error("bad_tensor", "data_offset must be 64-byte aligned");
            if (d.data_size == 0 && d.data_offset != 0)
                return V3Status::error("bad_tensor", "empty data must have data_offset 0");
            uint64_t end = 0;
            if (!checked_add(d.data_offset, d.data_size, end))
                return V3Status::error("bad_tensor", "data region overflow");
        }
    }
    return V3Status::ok();
}

}  // namespace v3
}  // namespace tensors
}  // namespace qbin
