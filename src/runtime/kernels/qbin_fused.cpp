// qbin v3 FusedKernels section metadata encoding/validation.
#include "qbin_fused.hpp"

#include <algorithm>
#include <cstring>
#include <limits>
#include <unordered_set>

#include "planner.hpp"

namespace qwan {
namespace kernels {
namespace {

constexpr char kMagicBytes[8] = {'Q', 'W', 'F', 'K', '3', '\0', '\0', '\0'};

void hash_u8(uint32_t& h, uint8_t v) {
    h ^= static_cast<uint32_t>(v);
    h *= 16777619u;
}
void hash_u16(uint32_t& h, uint16_t v) {
    hash_u8(h, static_cast<uint8_t>(v & 0xFFu));
    hash_u8(h, static_cast<uint8_t>((v >> 8) & 0xFFu));
}
void hash_u32(uint32_t& h, uint32_t v) {
    for (int i = 0; i < 4; ++i) hash_u8(h, static_cast<uint8_t>((v >> (i * 8)) & 0xFFu));
}
void hash_u64(uint32_t& h, uint64_t v) {
    for (int i = 0; i < 8; ++i) hash_u8(h, static_cast<uint8_t>((v >> (i * 8)) & 0xFFu));
}

void append_u16(std::vector<uint8_t>& out, uint16_t v) {
    out.push_back(static_cast<uint8_t>(v & 0xFFu));
    out.push_back(static_cast<uint8_t>((v >> 8) & 0xFFu));
}
void append_u32(std::vector<uint8_t>& out, uint32_t v) {
    for (int i = 0; i < 4; ++i) {
        out.push_back(static_cast<uint8_t>((v >> (i * 8)) & 0xFFu));
    }
}
void append_u64(std::vector<uint8_t>& out, uint64_t v) {
    for (int i = 0; i < 8; ++i) {
        out.push_back(static_cast<uint8_t>((v >> (i * 8)) & 0xFFu));
    }
}

struct Reader {
    const uint8_t* data = nullptr;
    size_t size = 0;
    size_t pos = 0;
    bool ok = true;

    bool need(size_t n) {
        if (!ok || pos > size || n > size - pos) {
            ok = false;
            return false;
        }
        return true;
    }
    uint8_t u8() {
        if (!need(1)) return 0;
        return data[pos++];
    }
    uint16_t u16() {
        if (!need(2)) return 0;
        uint16_t v = static_cast<uint16_t>(data[pos]) |
                     (static_cast<uint16_t>(data[pos + 1]) << 8);
        pos += 2;
        return v;
    }
    uint32_t u32() {
        if (!need(4)) return 0;
        uint32_t v = 0;
        for (int i = 0; i < 4; ++i) {
            v |= static_cast<uint32_t>(data[pos + i]) << (i * 8);
        }
        pos += 4;
        return v;
    }
    uint64_t u64() {
        if (!need(8)) return 0;
        uint64_t v = 0;
        for (int i = 0; i < 8; ++i) {
            v |= static_cast<uint64_t>(data[pos + i]) << (i * 8);
        }
        pos += 8;
        return v;
    }
    void bytes(char* dst, size_t n) {
        if (!need(n)) {
            std::memset(dst, 0, n);
            return;
        }
        std::memcpy(dst, data + pos, n);
        pos += n;
    }
};

void encode_desc(std::vector<uint8_t>& out, const FusedKernelDesc& d) {
    append_u32(out, d.kernel_id);
    append_u16(out, d.op_kind);
    append_u16(out, d.flags);
    append_u32(out, d.pattern);
    append_u32(out, d.layout);
    append_u32(out, d.quant_format);
    append_u32(out, d.activation);
    append_u32(out, d.norm_kind);
    append_u32(out, d.element_type);
    append_u32(out, d.simd_hint);
    append_u32(out, d.reserved0);
    append_u64(out, static_cast<uint64_t>(d.m));
    append_u64(out, static_cast<uint64_t>(d.n));
    append_u64(out, static_cast<uint64_t>(d.k));
    append_u64(out, d.weight_bytes);
    append_u64(out, d.activation_bytes);
    append_u64(out, d.workspace_bytes);
    append_u64(out, d.bandwidth_saved_bytes);
    append_u64(out, d.expected_flops);
    append_u32(out, d.tile_m);
    append_u32(out, d.tile_n);
    append_u32(out, d.tile_k);
    append_u32(out, d.group_size);
    append_u32(out, d.alignment);
    append_u32(out, d.descriptor_hash);
}

FusedKernelDesc decode_desc(Reader& r) {
    FusedKernelDesc d{};
    d.kernel_id = r.u32();
    d.op_kind = r.u16();
    d.flags = r.u16();
    d.pattern = r.u32();
    d.layout = r.u32();
    d.quant_format = r.u32();
    d.activation = r.u32();
    d.norm_kind = r.u32();
    d.element_type = r.u32();
    d.simd_hint = r.u32();
    d.reserved0 = r.u32();
    d.m = static_cast<int64_t>(r.u64());
    d.n = static_cast<int64_t>(r.u64());
    d.k = static_cast<int64_t>(r.u64());
    d.weight_bytes = r.u64();
    d.activation_bytes = r.u64();
    d.workspace_bytes = r.u64();
    d.bandwidth_saved_bytes = r.u64();
    d.expected_flops = r.u64();
    d.tile_m = r.u32();
    d.tile_n = r.u32();
    d.tile_k = r.u32();
    d.group_size = r.u32();
    d.alignment = r.u32();
    d.descriptor_hash = r.u32();
    return d;
}

}  // namespace

uint32_t compute_fused_desc_hash(const FusedKernelDesc& d) {
    uint32_t h = 2166136261u;
    hash_u32(h, d.kernel_id);
    hash_u16(h, d.op_kind);
    hash_u16(h, d.flags);
    hash_u32(h, d.pattern);
    hash_u32(h, d.layout);
    hash_u32(h, d.quant_format);
    hash_u32(h, d.activation);
    hash_u32(h, d.norm_kind);
    hash_u32(h, d.element_type);
    hash_u32(h, d.simd_hint);
    hash_u32(h, d.reserved0);
    hash_u64(h, static_cast<uint64_t>(d.m));
    hash_u64(h, static_cast<uint64_t>(d.n));
    hash_u64(h, static_cast<uint64_t>(d.k));
    hash_u64(h, d.weight_bytes);
    hash_u64(h, d.activation_bytes);
    hash_u64(h, d.workspace_bytes);
    hash_u64(h, d.bandwidth_saved_bytes);
    hash_u64(h, d.expected_flops);
    hash_u32(h, d.tile_m);
    hash_u32(h, d.tile_n);
    hash_u32(h, d.tile_k);
    hash_u32(h, d.group_size);
    hash_u32(h, d.alignment);
    return h;
}

FusedKernelTable finalize_fused_kernel_table(FusedKernelTable table) {
    std::memcpy(table.header.magic, kMagicBytes, 8);
    table.header.version_major = 3;
    table.header.version_minor = 0;
    table.header.header_size = kFusedKernelsHeaderSize;
    table.header.record_size = kFusedKernelDescSize;
    table.header.kernel_count = static_cast<uint32_t>(table.kernels.size());
    table.header.reserved0 = 0;
    bool sorted = true;
    for (size_t i = 1; i < table.kernels.size(); ++i) {
        if (table.kernels[i - 1].kernel_id >= table.kernels[i].kernel_id) {
            sorted = false;
            break;
        }
    }
    table.header.flags &= ~static_cast<uint32_t>(kFusedHeaderSortedById);
    if (sorted && !table.kernels.empty()) {
        table.header.flags |= static_cast<uint32_t>(kFusedHeaderSortedById);
    }
    for (FusedKernelDesc& d : table.kernels) {
        d.reserved0 = 0;
        d.descriptor_hash = compute_fused_desc_hash(d);
    }
    return table;
}

uint32_t fused_simd_hint_for(SimdLevel level) {
    switch (level) {
        case SimdLevel::Scalar:
            return kFusedSimdScalar;
        case SimdLevel::Neon:
            return kFusedSimdNeon;
        case SimdLevel::Avx2:
            return kFusedSimdAvx2;
    }
    return kFusedSimdAuto;
}

FusedKernelDesc make_fused_linear_desc(const FusedLinearConfig& cfg,
                                       int64_t m, int64_t n, int64_t k,
                                       uint32_t kernel_id,
                                       ElementType weight_type,
                                       uint32_t weight_bits,
                                       int64_t group_size,
                                       uint32_t simd_hint, uint32_t tile_m,
                                       uint32_t tile_n, uint32_t tile_k) {
    FusedKernelDesc d{};
    const uint32_t bits = weight_bits > 0 ? weight_bits : 32;
    const bool quantized = bits < 32;
    d.kernel_id = kernel_id;
    d.op_kind = static_cast<uint16_t>(quantized
        ? FusedOpKind::QuantMatMulFusion
        : FusedOpKind::MatMulBiasNormAct);
    d.flags = 0;
    if (quantized) d.flags |= static_cast<uint16_t>(kFusedKernelQuantized);
    if (cfg.norm != NormKind::None) d.flags |= static_cast<uint16_t>(kFusedKernelFusedNorm);
    if (cfg.activation != ActivationKind::None) {
        d.flags |= static_cast<uint16_t>(kFusedKernelFusedActivation);
    }
    if (cfg.add_residual) {
        d.flags |= static_cast<uint16_t>(kFusedKernelFusedResidual);
    }
    d.pattern = kFusedPatternMatMul | kFusedPatternBias;
    if (cfg.norm != NormKind::None) d.pattern |= kFusedPatternNorm;
    if (cfg.activation != ActivationKind::None) d.pattern |= kFusedPatternActivation;
    if (cfg.add_residual) d.pattern |= kFusedPatternResidual;
    if (quantized) d.pattern |= kFusedPatternQuantDequant;
    d.layout = static_cast<uint32_t>(FusedKernelLayout::BlockedTile);
    if (quantized) {
        if (weight_type == ElementType::I8 || bits == 8) {
            d.quant_format = static_cast<uint32_t>(QuantFormat::Int8);
        } else {
            d.quant_format = static_cast<uint32_t>(QuantFormat::Int4Group);
        }
    } else {
        d.quant_format = 0;
    }
    d.activation = static_cast<uint32_t>(cfg.activation);
    d.norm_kind = static_cast<uint32_t>(cfg.norm);
    d.element_type = static_cast<uint32_t>(weight_type);
    d.simd_hint = simd_hint;
    d.m = m;
    d.n = n;
    d.k = k;
    const int64_t tm = tile_m == 0 ? 1 : static_cast<int64_t>(tile_m);
    const uint64_t row_bytes = (static_cast<uint64_t>(k > 0 ? k : 0) * bits + 7) / 8;
    const uint64_t groups = quantized
        ? (group_size > 0 && k > 0 ? (static_cast<uint64_t>(k) +
                                      static_cast<uint64_t>(group_size) - 1) /
                                         static_cast<uint64_t>(group_size)
                                   : 1)
        : 0;
    const uint64_t meta_bytes = quantized ? groups * 8ull : 0;
    const uint64_t row_sets = m > 0 ? (static_cast<uint64_t>(m) +
                                       static_cast<uint64_t>(tm) - 1) /
                                          static_cast<uint64_t>(tm)
                                    : 0;
    d.weight_bytes = (n > 0 ? static_cast<uint64_t>(n) : 0) *
                     (row_bytes + meta_bytes) * row_sets;
    const uint64_t act = static_cast<uint64_t>(m > 0 ? m : 0) *
                         static_cast<uint64_t>(k > 0 ? k : 0) * sizeof(float) +
                         static_cast<uint64_t>(m > 0 ? m : 0) *
                         static_cast<uint64_t>(n > 0 ? n : 0) * sizeof(float);
    d.activation_bytes = act;
    d.workspace_bytes = 0;
    const bool fused_epilogue = cfg.norm != NormKind::None ||
                                cfg.activation != ActivationKind::None;
    d.bandwidth_saved_bytes = fused_epilogue
        ? unfused_epilogue_extra_bytes(m, n)
        : 0;
    d.expected_flops = (m > 0 && n > 0 && k > 0)
        ? 2ull * static_cast<uint64_t>(m) * static_cast<uint64_t>(n) *
              static_cast<uint64_t>(k)
        : 0;
    d.tile_m = tile_m == 0 ? 1 : tile_m;
    d.tile_n = tile_n == 0 ? 64 : tile_n;
    d.tile_k = tile_k == 0 ? 64 : tile_k;
    d.group_size = group_size > 0 ? static_cast<uint32_t>(group_size) : 0;
    d.alignment = 64;
    d.descriptor_hash = compute_fused_desc_hash(d);
    return d;
}

FusedKernelDesc make_fused_attention_desc(const FusedAttentionShape& shape,
                                          bool backward, uint32_t kernel_id,
                                          uint32_t simd_hint, uint32_t tile_k) {
    FusedKernelDesc d{};
    d.kernel_id = kernel_id;
    d.op_kind = static_cast<uint16_t>(backward
        ? FusedOpKind::AttentionBackward
        : FusedOpKind::AttentionForward);
    if (shape.causal) d.flags |= static_cast<uint16_t>(kFusedKernelCausal);
    if (shape.kv_heads != shape.heads) d.flags |= static_cast<uint16_t>(kFusedKernelGqa);
    if (backward) d.flags |= static_cast<uint16_t>(kFusedKernelBackward);
    d.pattern = kFusedPatternAttention | kFusedPatternSoftmax;
    d.layout = static_cast<uint32_t>(FusedKernelLayout::HeadMajor);
    d.quant_format = 0;
    d.activation = static_cast<uint32_t>(ActivationKind::None);
    d.norm_kind = static_cast<uint32_t>(NormKind::None);
    d.element_type = static_cast<uint32_t>(ElementType::F32);
    d.simd_hint = simd_hint;
    const uint64_t b = shape.batch > 0 ? static_cast<uint64_t>(shape.batch) : 0;
    const uint64_t h = shape.heads > 0 ? static_cast<uint64_t>(shape.heads) : 0;
    const uint64_t hkv = shape.kv_heads > 0 ? static_cast<uint64_t>(shape.kv_heads) : 0;
    const uint64_t tq = shape.seq_q > 0 ? static_cast<uint64_t>(shape.seq_q) : 0;
    const uint64_t tk = shape.seq_k > 0 ? static_cast<uint64_t>(shape.seq_k) : 0;
    const uint64_t dim = shape.head_dim > 0 ? static_cast<uint64_t>(shape.head_dim) : 0;
    d.m = static_cast<int64_t>(b * h);
    d.n = static_cast<int64_t>(tq);
    d.k = static_cast<int64_t>(tk);
    d.weight_bytes = 2ull * b * tk * hkv * dim * sizeof(float);
    const uint64_t q_bytes = b * tq * h * dim * sizeof(float);
    d.activation_bytes = backward ? 3ull * q_bytes : q_bytes;
    const uint32_t tk_tile = tile_k == 0 ? 64 : tile_k;
    d.workspace_bytes = static_cast<uint64_t>(tk_tile) * sizeof(float);
    const uint64_t score_elems = b * h * tq * tk;
    d.bandwidth_saved_bytes = score_elems * sizeof(float) * (backward ? 32ull : 16ull);
    const uint64_t pair = score_elems * dim;
    d.expected_flops = pair * (backward ? 10ull : 4ull);
    d.tile_m = 64;
    d.tile_n = 1;
    d.tile_k = tk_tile;
    d.group_size = static_cast<uint32_t>(dim);
    d.alignment = 64;
    d.descriptor_hash = compute_fused_desc_hash(d);
    return d;
}

Status validate_fused_kernel_table(const FusedKernelTable& table,
                                   std::string* error) {
    auto fail = [&](const std::string& msg) {
        if (error) *error = msg;
        return Status::error(StatusCode::InvalidArgument, msg);
    };
    const char expected_magic[8] = {'Q', 'W', 'F', 'K', '3', '\0', '\0', '\0'};
    if (std::memcmp(table.header.magic, expected_magic, 8) != 0) {
        return fail("bad FusedKernels magic");
    }
    if (table.header.version_major != 3 || table.header.version_minor != 0) {
        return fail("unsupported FusedKernels version");
    }
    if (table.header.header_size != kFusedKernelsHeaderSize) {
        return fail("FusedKernels header_size must be 48");
    }
    if (table.header.record_size != kFusedKernelDescSize) {
        return fail("FusedKernels record_size must be 128");
    }
    if (table.header.kernel_count != table.kernels.size()) {
        return fail("FusedKernels kernel_count does not match record count");
    }
    if ((table.header.flags & ~static_cast<uint32_t>(kFusedHeaderSortedById)) != 0) {
        return fail("unknown FusedKernels header flags");
    }
    if (table.header.reserved0 != 0) return fail("FusedKernels reserved0 must be 0");

    std::unordered_set<uint32_t> ids;
    ids.reserve(table.kernels.size());
    bool sorted = true;
    for (size_t i = 0; i < table.kernels.size(); ++i) {
        const FusedKernelDesc& d = table.kernels[i];
        if (d.kernel_id == 0) return fail("kernel_id must be non-zero");
        if (!ids.insert(d.kernel_id).second) {
            return fail("duplicate kernel_id: " + std::to_string(d.kernel_id));
        }
        if (i > 0 && table.kernels[i - 1].kernel_id >= d.kernel_id) sorted = false;
        if (d.reserved0 != 0) return fail("FusedKernelDesc reserved0 must be 0");
        if (d.op_kind < static_cast<uint16_t>(FusedOpKind::MatMulBiasNormAct) ||
            d.op_kind > static_cast<uint16_t>(FusedOpKind::OffloadDispatch)) {
            return fail("unknown FusedKernelDesc op_kind");
        }
        if (d.layout > static_cast<uint32_t>(FusedKernelLayout::OffloadBuffers)) {
            return fail("unknown FusedKernelDesc layout");
        }
        if (d.quant_format > static_cast<uint32_t>(QuantFormat::Int4Group)) {
            return fail("unknown FusedKernelDesc quant_format");
        }
        if (d.activation > static_cast<uint32_t>(ActivationKind::Sigmoid)) {
            return fail("unknown FusedKernelDesc activation");
        }
        if (d.norm_kind > static_cast<uint32_t>(NormKind::RmsNorm)) {
            return fail("unknown FusedKernelDesc norm_kind");
        }
        if (d.element_type > static_cast<uint32_t>(ElementType::I4)) {
            return fail("unknown FusedKernelDesc element_type");
        }
        if (d.simd_hint > kFusedSimdAvx2) {
            return fail("unknown FusedKernelDesc simd_hint");
        }
        if (d.m < 0 || d.n < 0 || d.k < 0) {
            return fail("negative FusedKernelDesc dimension");
        }
        if (d.tile_m == 0 || d.tile_n == 0 || d.tile_k == 0) {
            return fail("FusedKernelDesc tile dimensions must be non-zero");
        }
        if (!is_power_of_two(d.alignment) || d.alignment < 64 ||
            d.alignment > (1u << 20)) {
            return fail("FusedKernelDesc alignment must be power of two in [64, 2^20]");
        }
        if (d.descriptor_hash != compute_fused_desc_hash(d)) {
            return fail("FusedKernelDesc descriptor_hash mismatch");
        }
        const FusedOpKind kind = static_cast<FusedOpKind>(d.op_kind);
        if (kind == FusedOpKind::MatMulBiasNormAct ||
            kind == FusedOpKind::QuantMatMulFusion) {
            if (d.n <= 0 || d.k <= 0) {
                return fail("matmul fused descriptor requires n>0 and k>0");
            }
            if ((d.pattern & kFusedPatternMatMul) == 0) {
                return fail("matmul fused descriptor pattern lacks matmul bit");
            }
            if (kind == FusedOpKind::QuantMatMulFusion &&
                (d.flags & kFusedKernelQuantized) == 0) {
                return fail("quant fused descriptor lacks quantized flag");
            }
        } else if (kind == FusedOpKind::AttentionForward ||
                   kind == FusedOpKind::AttentionBackward) {
            if (d.m <= 0 || d.n <= 0 || d.k <= 0 || d.group_size == 0) {
                return fail("attention fused descriptor requires dims and head_dim");
            }
            if ((d.pattern & kFusedPatternAttention) == 0) {
                return fail("attention fused descriptor pattern lacks attention bit");
            }
        } else if (kind == FusedOpKind::NormActivation) {
            if (d.m <= 0 || d.n <= 0) {
                return fail("norm/activation descriptor requires m,n>0");
            }
        }
    }
    if ((table.header.flags & kFusedHeaderSortedById) != 0 && !sorted) {
        return fail("sorted flag set but kernel_ids are not strictly ascending");
    }
    return Status::success();
}

Status encode_fused_kernels(const FusedKernelTable& table,
                            std::vector<uint8_t>* out, std::string* error) {
    if (!out) return Status::error(StatusCode::InvalidArgument, "null output vector");
    FusedKernelTable t = finalize_fused_kernel_table(table);
    Status st = validate_fused_kernel_table(t, error);
    if (!st.ok()) return st;
    const uint64_t total = static_cast<uint64_t>(kFusedKernelsHeaderSize) +
                           static_cast<uint64_t>(kFusedKernelDescSize) *
                               t.kernels.size();
    if (total > static_cast<uint64_t>(std::numeric_limits<size_t>::max())) {
        return Status::error(StatusCode::OutOfBounds, "encoded FusedKernels too large");
    }
    std::vector<uint8_t> buf;
    buf.reserve(static_cast<size_t>(total));
    buf.insert(buf.end(), t.header.magic, t.header.magic + 8);
    append_u16(buf, t.header.version_major);
    append_u16(buf, t.header.version_minor);
    append_u32(buf, t.header.header_size);
    append_u32(buf, t.header.record_size);
    append_u32(buf, t.header.kernel_count);
    append_u32(buf, t.header.flags);
    append_u32(buf, t.header.reserved0);
    append_u64(buf, t.header.capability_mask);
    append_u64(buf, t.header.extension_bits);
    for (const FusedKernelDesc& d : t.kernels) encode_desc(buf, d);
    if (buf.size() != static_cast<size_t>(total)) {
        return Status::error(StatusCode::RuntimeError, "encoded size mismatch");
    }
    *out = std::move(buf);
    return Status::success();
}

Status decode_fused_kernels(const uint8_t* data, size_t size,
                            FusedKernelTable* out, std::string* error) {
    if (!out) return Status::error(StatusCode::InvalidArgument, "null output table");
    if (!data) return Status::error(StatusCode::InvalidArgument, "null section data");
    *out = FusedKernelTable{};
    if (size < kFusedKernelsHeaderSize) {
        if (error) *error = "FusedKernels payload shorter than header";
        return Status::error(StatusCode::OutOfBounds, "FusedKernels payload too short");
    }
    Reader r;
    r.data = data;
    r.size = size;
    FusedKernelTable t;
    r.bytes(t.header.magic, 8);
    t.header.version_major = r.u16();
    t.header.version_minor = r.u16();
    t.header.header_size = r.u32();
    t.header.record_size = r.u32();
    t.header.kernel_count = r.u32();
    t.header.flags = r.u32();
    t.header.reserved0 = r.u32();
    t.header.capability_mask = r.u64();
    t.header.extension_bits = r.u64();
    if (!r.ok) {
        if (error) *error = "truncated FusedKernels header";
        return Status::error(StatusCode::OutOfBounds, "truncated header");
    }
    const uint64_t expected = static_cast<uint64_t>(kFusedKernelsHeaderSize) +
                              static_cast<uint64_t>(kFusedKernelDescSize) *
                                  static_cast<uint64_t>(t.header.kernel_count);
    if (expected != static_cast<uint64_t>(size)) {
        if (error) *error = "FusedKernels payload size does not match count";
        return Status::error(StatusCode::OutOfBounds,
                             "FusedKernels payload size mismatch");
    }
    if (t.header.kernel_count > 65536u) {
        if (error) *error = "FusedKernels kernel_count exceeds limit";
        return Status::error(StatusCode::OutOfBounds, "kernel_count too large");
    }
    t.kernels.reserve(t.header.kernel_count);
    for (uint32_t i = 0; i < t.header.kernel_count; ++i) {
        t.kernels.push_back(decode_desc(r));
    }
    if (!r.ok || r.pos != size) {
        if (error) *error = "truncated FusedKernels descriptor table";
        return Status::error(StatusCode::OutOfBounds, "truncated descriptor table");
    }
    Status st = validate_fused_kernel_table(t, error);
    if (!st.ok()) return st;
    *out = std::move(t);
    return Status::success();
}

uint64_t fused_table_bandwidth_saved(const FusedKernelTable& table) {
    uint64_t total = 0;
    for (const FusedKernelDesc& d : table.kernels) {
        if (std::numeric_limits<uint64_t>::max() - total < d.bandwidth_saved_bytes) {
            return std::numeric_limits<uint64_t>::max();
        }
        total += d.bandwidth_saved_bytes;
    }
    return total;
}

bool lookup_fused_kernel(const FusedKernelTable& table, uint32_t kernel_id,
                         FusedKernelDesc* out) {
    for (const FusedKernelDesc& d : table.kernels) {
        if (d.kernel_id == kernel_id) {
            if (out) *out = d;
            return true;
        }
    }
    return false;
}

}  // namespace kernels
}  // namespace qwan
