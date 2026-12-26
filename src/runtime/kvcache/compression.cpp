#include "compression.hpp"

#include <algorithm>
#include <cmath>
#include <cstring>
#include <limits>
#include <vector>

namespace qwan {
namespace runtime {
namespace kvcache {

namespace {

inline void put_u32(std::uint8_t* p, std::uint32_t v) noexcept {
    p[0] = static_cast<std::uint8_t>(v & 0xFFu);
    p[1] = static_cast<std::uint8_t>((v >> 8) & 0xFFu);
    p[2] = static_cast<std::uint8_t>((v >> 16) & 0xFFu);
    p[3] = static_cast<std::uint8_t>((v >> 24) & 0xFFu);
}

inline std::uint32_t get_u32(const std::uint8_t* p) noexcept {
    return static_cast<std::uint32_t>(p[0]) |
           (static_cast<std::uint32_t>(p[1]) << 8) |
           (static_cast<std::uint32_t>(p[2]) << 16) |
           (static_cast<std::uint32_t>(p[3]) << 24);
}

inline void put_f32(std::uint8_t* p, float f) noexcept {
    std::uint32_t u = 0;
    std::memcpy(&u, &f, sizeof(u));
    put_u32(p, u);
}

inline float get_f32(const std::uint8_t* p) noexcept {
    const std::uint32_t u = get_u32(p);
    float f = 0.0f;
    std::memcpy(&f, &u, sizeof(f));
    return f;
}

inline bool mul_ok(std::size_t a, std::size_t b, std::size_t& out) noexcept {
    if (a != 0 && b > std::numeric_limits<std::size_t>::max() / a) return false;
    out = a * b;
    return true;
}

std::size_t value_bytes(StorageFormat fmt, std::uint32_t n) noexcept {
    switch (fmt) {
        case StorageFormat::F32: return static_cast<std::size_t>(n) * 4u;
        case StorageFormat::F16: return static_cast<std::size_t>(n) * 2u;
        case StorageFormat::Int8: return static_cast<std::size_t>(n);
        case StorageFormat::Int4: return (static_cast<std::size_t>(n) + 1u) / 2u;
    }
    return 0;
}

bool is_quant(StorageFormat fmt) noexcept {
    return fmt == StorageFormat::Int8 || fmt == StorageFormat::Int4;
}

std::uint32_t group_count(const KvCacheConfig& cfg, std::uint32_t vec_dim) {
    if (!is_quant(cfg.compression.format)) return 0;
    if (cfg.compression.granularity == QuantGranularity::PerHead) return 1;
    const std::uint32_t gs = cfg.compression.group_size;
    return (vec_dim + gs - 1u) / gs;
}

// Quantizes one vector of length n.  `values` receives value_bytes bytes and
// `scales` receives scale_count * 4 bytes (may be null when no scales).
void encode_vector(const float* src, std::uint32_t n,
                   const KvCacheConfig& cfg, std::uint8_t* values,
                   std::uint8_t* scales) {
    const StorageFormat fmt = cfg.compression.format;
    if (fmt == StorageFormat::F32) {
        for (std::uint32_t i = 0; i < n; ++i)
            put_f32(values + static_cast<std::size_t>(i) * 4u, src[i]);
        return;
    }
    if (fmt == StorageFormat::F16) {
        for (std::uint32_t i = 0; i < n; ++i) {
            const std::uint16_t h = BlockCodec::float_to_f16(src[i]);
            values[static_cast<std::size_t>(i) * 2u] =
                static_cast<std::uint8_t>(h & 0xFFu);
            values[static_cast<std::size_t>(i) * 2u + 1u] =
                static_cast<std::uint8_t>((h >> 8) & 0xFFu);
        }
        return;
    }

    const bool int4 = fmt == StorageFormat::Int4;
    const float qmax = int4 ? 7.0f : 127.0f;
    const std::uint32_t groups = group_count(cfg, n);
    const bool per_group = cfg.compression.granularity == QuantGranularity::PerGroup;
    const std::uint32_t gs = cfg.compression.group_size;
    if (int4) std::memset(values, 0, value_bytes(fmt, n));

    for (std::uint32_t g = 0; g < groups; ++g) {
        const std::uint32_t start = per_group ? g * gs : 0u;
        const std::uint32_t end = per_group
                                      ? std::min(n, start + gs)
                                      : n;
        float max_abs = 0.0f;
        for (std::uint32_t i = start; i < end; ++i) {
            const float a = std::fabs(src[i]);
            if (a > max_abs) max_abs = a;
        }
        const float scale = max_abs > 0.0f ? (max_abs / qmax) : 0.0f;
        put_f32(scales + static_cast<std::size_t>(g) * 4u, scale);
        for (std::uint32_t i = start; i < end; ++i) {
            int q = 0;
            if (scale > 0.0f) {
                const float scaled = src[i] / scale;
                long r = std::lround(scaled);
                const long lo = int4 ? -7 : -127;
                const long hi = int4 ? 7 : 127;
                if (r < lo) r = lo;
                if (r > hi) r = hi;
                q = static_cast<int>(r);
            }
            if (int4) {
                const std::uint8_t nib = static_cast<std::uint8_t>(q) & 0x0Fu;
                const std::size_t byte = static_cast<std::size_t>(i) / 2u;
                if ((i & 1u) == 0u)
                    values[byte] = static_cast<std::uint8_t>(
                        (values[byte] & 0xF0u) | nib);
                else
                    values[byte] = static_cast<std::uint8_t>(
                        (values[byte] & 0x0Fu) | (nib << 4));
            } else {
                values[i] = static_cast<std::uint8_t>(
                    static_cast<std::int8_t>(q));
            }
        }
    }
}

void decode_vector(const std::uint8_t* values, const std::uint8_t* scales,
                   std::uint32_t n, const KvCacheConfig& cfg, float* dst) {
    const StorageFormat fmt = cfg.compression.format;
    if (fmt == StorageFormat::F32) {
        for (std::uint32_t i = 0; i < n; ++i)
            dst[i] = get_f32(values + static_cast<std::size_t>(i) * 4u);
        return;
    }
    if (fmt == StorageFormat::F16) {
        for (std::uint32_t i = 0; i < n; ++i) {
            const std::uint16_t h =
                static_cast<std::uint16_t>(values[static_cast<std::size_t>(i) * 2u]) |
                (static_cast<std::uint16_t>(
                     values[static_cast<std::size_t>(i) * 2u + 1u]) << 8);
            dst[i] = BlockCodec::f16_to_float(h);
        }
        return;
    }
    const bool int4 = fmt == StorageFormat::Int4;
    const bool per_group = cfg.compression.granularity == QuantGranularity::PerGroup;
    const std::uint32_t gs = cfg.compression.group_size;
    const std::uint32_t groups = group_count(cfg, n);
    for (std::uint32_t g = 0; g < groups; ++g) {
        const std::uint32_t start = per_group ? g * gs : 0u;
        const std::uint32_t end = per_group
                                      ? std::min(n, start + gs)
                                      : n;
        const float scale = get_f32(scales + static_cast<std::size_t>(g) * 4u);
        for (std::uint32_t i = start; i < end; ++i) {
            int q = 0;
            if (int4) {
                const std::uint8_t nib =
                    static_cast<std::uint8_t>(
                        (values[static_cast<std::size_t>(i) / 2u] >>
                         ((i & 1u) ? 4 : 0)) & 0x0Fu);
                q = (nib & 0x08u) ? static_cast<int>(nib) - 16
                                  : static_cast<int>(nib);
            } else {
                q = static_cast<int>(
                    static_cast<std::int8_t>(values[i]));
            }
            dst[i] = static_cast<float>(q) * scale;
        }
    }
}

// Symmetric Jacobi eigendecomposition: A = V diag(evals) V^T.
void jacobi_symmetric(std::vector<double>& a, int n,
                      std::vector<double>& evals,
                      std::vector<double>& v) {
    v.assign(static_cast<std::size_t>(n) * n, 0.0);
    for (int i = 0; i < n; ++i) v[static_cast<std::size_t>(i) * n + i] = 1.0;
    const int max_iter = std::max(1, 60 * n * n);
    for (int iter = 0; iter < max_iter; ++iter) {
        int p = 0, q = 1;
        double maxv = 0.0;
        double maxdiag = 0.0;
        for (int i = 0; i < n; ++i) {
            const double di = std::fabs(a[static_cast<std::size_t>(i) * n + i]);
            if (di > maxdiag) maxdiag = di;
        }
        for (int i = 0; i < n; ++i) {
            for (int j = i + 1; j < n; ++j) {
                const double x =
                    std::fabs(a[static_cast<std::size_t>(i) * n + j]);
                if (x > maxv) {
                    maxv = x;
                    p = i;
                    q = j;
                }
            }
        }
        if (n < 2 || maxv <= 1e-12 * (1.0 + maxdiag)) break;
        const double app = a[static_cast<std::size_t>(p) * n + p];
        const double aqq = a[static_cast<std::size_t>(q) * n + q];
        const double apq = a[static_cast<std::size_t>(p) * n + q];
        if (apq == 0.0) continue;
        const double theta = (aqq - app) / (2.0 * apq);
        const double sign = theta >= 0.0 ? 1.0 : -1.0;
        const double t = sign / (std::fabs(theta) + std::sqrt(theta * theta + 1.0));
        const double c = 1.0 / std::sqrt(t * t + 1.0);
        const double s = t * c;
        for (int i = 0; i < n; ++i) {
            if (i == p || i == q) continue;
            const double aip = a[static_cast<std::size_t>(i) * n + p];
            const double aiq = a[static_cast<std::size_t>(i) * n + q];
            const double nip = c * aip - s * aiq;
            const double niq = s * aip + c * aiq;
            a[static_cast<std::size_t>(i) * n + p] = nip;
            a[static_cast<std::size_t>(p) * n + i] = nip;
            a[static_cast<std::size_t>(i) * n + q] = niq;
            a[static_cast<std::size_t>(q) * n + i] = niq;
        }
        a[static_cast<std::size_t>(p) * n + p] = app - t * apq;
        a[static_cast<std::size_t>(q) * n + q] = aqq + t * apq;
        a[static_cast<std::size_t>(p) * n + q] = 0.0;
        a[static_cast<std::size_t>(q) * n + p] = 0.0;
        for (int i = 0; i < n; ++i) {
            const double vip = v[static_cast<std::size_t>(i) * n + p];
            const double viq = v[static_cast<std::size_t>(i) * n + q];
            v[static_cast<std::size_t>(i) * n + p] = c * vip - s * viq;
            v[static_cast<std::size_t>(i) * n + q] = s * vip + c * viq;
        }
    }
    evals.resize(static_cast<std::size_t>(n));
    for (int i = 0; i < n; ++i)
        evals[static_cast<std::size_t>(i)] =
            a[static_cast<std::size_t>(i) * n + i];
}

}  // namespace

std::uint16_t BlockCodec::float_to_f16(float value) noexcept {
    std::uint32_t x = 0;
    std::memcpy(&x, &value, sizeof(x));
    const std::uint16_t sign = static_cast<std::uint16_t>((x >> 16) & 0x8000u);
    const std::uint32_t fexp = (x >> 23) & 0xFFu;
    const std::uint32_t mant = x & 0x007FFFFFu;
    if (fexp == 0xFFu) {
        if (mant != 0) return static_cast<std::uint16_t>(sign | 0x7E00u);
        return static_cast<std::uint16_t>(sign | 0x7C00u);
    }
    const int e = static_cast<int>(fexp) - 127 + 15;
    if (e >= 31) return static_cast<std::uint16_t>(sign | 0x7C00u);
    if (e <= 0) {
        if (e < -10) return sign;
        const std::uint32_t m = mant | 0x00800000u;
        const int shift = 14 - e;
        if (shift >= 32) return sign;
        const std::uint32_t round = shift > 0 ? (1u << (shift - 1)) : 0u;
        const std::uint32_t frac = (m + round) >> shift;
        if (frac >= 1024u)
            return static_cast<std::uint16_t>(sign | 0x0400u);
        return static_cast<std::uint16_t>(sign | frac);
    }
    std::uint32_t m = mant;
    std::uint32_t he = static_cast<std::uint32_t>(e);
    m += 0x00001000u;
    if (m & 0x00800000u) {
        m = 0;
        ++he;
        if (he >= 31u) return static_cast<std::uint16_t>(sign | 0x7C00u);
    }
    return static_cast<std::uint16_t>(sign | (he << 10) | (m >> 13));
}

float BlockCodec::f16_to_float(std::uint16_t h) noexcept {
    const std::uint32_t sign = (static_cast<std::uint32_t>(h) & 0x8000u) << 16;
    const std::uint32_t exp = (static_cast<std::uint32_t>(h) >> 10) & 0x1Fu;
    std::uint32_t mant = static_cast<std::uint32_t>(h) & 0x03FFu;
    std::uint32_t bits = 0;
    if (exp == 0) {
        if (mant == 0) {
            bits = sign;
        } else {
            int e = -14;
            while ((mant & 0x0400u) == 0) {
                mant <<= 1;
                --e;
            }
            mant &= 0x03FFu;
            const std::uint32_t fe = static_cast<std::uint32_t>(e + 127);
            bits = sign | (fe << 23) | (mant << 13);
        }
    } else if (exp == 31) {
        bits = sign | 0x7F800000u | (mant << 13);
    } else {
        const std::uint32_t fe = exp - 15u + 127u;
        bits = sign | (fe << 23) | (mant << 13);
    }
    float out = 0.0f;
    std::memcpy(&out, &bits, sizeof(out));
    return out;
}

Status BlockCodec::initialize(const KvCacheConfig& cfg, BlockLayout* out) {
    Status st = validate_config(cfg);
    if (st != Status::Ok) return st;
    cfg_ = cfg;
    BlockLayout l;
    const std::uint32_t L = cfg.num_layers;
    const std::uint32_t H = cfg.num_kv_heads;
    const std::uint32_t D = cfg.head_dim;
    const std::uint32_t B = cfg.block_size;
    const std::uint32_t r = cfg.compression.low_rank;
    l.low_rank = r > 0;
    l.rank = r;
    const std::uint32_t vec_dim = l.low_rank ? r : D;
    l.groups_per_vec = group_count(cfg, vec_dim);
    l.value_bytes_per_vec = value_bytes(cfg.compression.format, vec_dim);
    l.scale_bytes_per_vec =
        is_quant(cfg.compression.format)
            ? static_cast<std::size_t>(l.groups_per_vec) * 4u
            : 0u;
    const std::uint32_t basis_groups = group_count(cfg, D);

    const std::size_t sD = D, sH = H, sB = B, sL = L;
    if (l.low_rank) {
        l.entry_bytes = 0;
        l.coeff_token_stride = l.value_bytes_per_vec + l.scale_bytes_per_vec;
        l.basis_row_value_bytes = value_bytes(cfg.compression.format, D);
        l.basis_row_scale_bytes =
            is_quant(cfg.compression.format)
                ? static_cast<std::size_t>(basis_groups) * 4u
                : 0u;
        l.basis_row_stride =
            l.basis_row_value_bytes + l.basis_row_scale_bytes;
        l.basis_bytes_per_head =
            static_cast<std::size_t>(r) * l.basis_row_stride;
        l.head_stride =
            l.basis_bytes_per_head + sB * l.coeff_token_stride;
        l.layer_kv_stride = sH * l.head_stride;
        l.layer_stride = 2u * l.layer_kv_stride;
        l.block_bytes = sL * l.layer_stride;
        l.staging_floats = sL * 2u * sB * sH * sD;
    } else {
        l.entry_bytes = l.value_bytes_per_vec + l.scale_bytes_per_vec;
        l.coeff_token_stride = 0;
        l.basis_row_stride = 0;
        l.basis_row_value_bytes = 0;
        l.basis_row_scale_bytes = 0;
        l.basis_bytes_per_head = 0;
        l.head_stride = l.entry_bytes;
        l.layer_kv_stride = sB * sH * l.entry_bytes;
        l.layer_stride = 2u * l.layer_kv_stride;
        l.block_bytes = sL * l.layer_stride;
        l.staging_floats = 0;
    }
    l.raw_block_bytes = sL * 2u * sB * sH * sD * 4u;
    layout_ = l;
    if (out != nullptr) *out = l;
    return Status::Ok;
}

void BlockCodec::encode_token(std::uint8_t* block, std::uint32_t token,
                              const float* keys, const float* values) const {
    if (block == nullptr || keys == nullptr || values == nullptr ||
        layout_.low_rank)
        return;
    const std::uint32_t L = cfg_.num_layers;
    const std::uint32_t H = cfg_.num_kv_heads;
    const std::uint32_t D = cfg_.head_dim;
    const std::size_t entry = layout_.entry_bytes;
    const std::size_t scales_off = layout_.value_bytes_per_vec;
    for (std::uint32_t l = 0; l < L; ++l) {
        for (std::uint32_t kv = 0; kv < 2; ++kv) {
            const float* src_all = kv == 0 ? keys : values;
            for (std::uint32_t h = 0; h < H; ++h) {
                const float* src = src_all +
                                   (static_cast<std::size_t>(l) * H + h) * D;
                const std::size_t off =
                    static_cast<std::size_t>(l) * layout_.layer_stride +
                    kv * layout_.layer_kv_stride +
                    (static_cast<std::size_t>(token) * H + h) * entry;
                std::uint8_t* dst = block + off;
                encode_vector(src, D, cfg_, dst,
                              scales_off < entry ? dst + scales_off : nullptr);
            }
        }
    }
}

void BlockCodec::decode_token(const std::uint8_t* block, std::uint32_t token,
                              float* keys, float* values) const {
    if (block == nullptr || keys == nullptr || values == nullptr) return;
    const std::uint32_t L = cfg_.num_layers;
    const std::uint32_t H = cfg_.num_kv_heads;
    const std::uint32_t D = cfg_.head_dim;
    if (!layout_.low_rank) {
        const std::size_t entry = layout_.entry_bytes;
        const std::size_t scales_off = layout_.value_bytes_per_vec;
        for (std::uint32_t l = 0; l < L; ++l) {
            for (std::uint32_t kv = 0; kv < 2; ++kv) {
                float* dst_all = kv == 0 ? keys : values;
                for (std::uint32_t h = 0; h < H; ++h) {
                    const std::size_t off =
                        static_cast<std::size_t>(l) * layout_.layer_stride +
                        kv * layout_.layer_kv_stride +
                        (static_cast<std::size_t>(token) * H + h) * entry;
                    const std::uint8_t* src = block + off;
                    float* dst = dst_all +
                                 (static_cast<std::size_t>(l) * H + h) * D;
                    decode_vector(src,
                                  scales_off < entry ? src + scales_off : nullptr,
                                  D, cfg_, dst);
                }
            }
        }
        return;
    }

    const std::uint32_t r = layout_.rank;
    std::vector<float> basis(static_cast<std::size_t>(r) * D);
    std::vector<float> coeff(r);
    const std::size_t basis_bytes = layout_.basis_bytes_per_head;
    for (std::uint32_t l = 0; l < L; ++l) {
        for (std::uint32_t kv = 0; kv < 2; ++kv) {
            float* dst_all = kv == 0 ? keys : values;
            for (std::uint32_t h = 0; h < H; ++h) {
                const std::size_t base =
                    static_cast<std::size_t>(l) * layout_.layer_stride +
                    kv * layout_.layer_kv_stride +
                    static_cast<std::size_t>(h) * layout_.head_stride;
                const std::uint8_t* bp = block + base;
                for (std::uint32_t k = 0; k < r; ++k) {
                    const std::uint8_t* brow =
                        bp + static_cast<std::size_t>(k) *
                                 layout_.basis_row_stride;
                    decode_vector(
                        brow,
                        layout_.basis_row_scale_bytes > 0
                            ? brow + layout_.basis_row_value_bytes
                            : nullptr,
                        D, cfg_,
                        basis.data() + static_cast<std::size_t>(k) * D);
                }
                const std::uint8_t* cp =
                    bp + basis_bytes +
                    static_cast<std::size_t>(token) * layout_.coeff_token_stride;
                decode_vector(cp,
                              layout_.value_bytes_per_vec <
                                      layout_.coeff_token_stride
                                  ? cp + layout_.value_bytes_per_vec
                                  : nullptr,
                              r, cfg_, coeff.data());
                float* dst = dst_all +
                             (static_cast<std::size_t>(l) * H + h) * D;
                for (std::uint32_t d = 0; d < D; ++d) {
                    double acc = 0.0;
                    for (std::uint32_t j = 0; j < r; ++j) {
                        acc += static_cast<double>(coeff[j]) *
                               static_cast<double>(
                                   basis[static_cast<std::size_t>(j) * D + d]);
                    }
                    dst[d] = static_cast<float>(acc);
                }
            }
        }
    }
}

void BlockCodec::write_staging_token(float* staging, std::uint32_t token,
                                     const float* keys,
                                     const float* values) const {
    if (!layout_.low_rank || staging == nullptr || keys == nullptr ||
        values == nullptr)
        return;
    const std::uint32_t L = cfg_.num_layers;
    const std::uint32_t H = cfg_.num_kv_heads;
    const std::uint32_t D = cfg_.head_dim;
    const std::uint32_t B = cfg_.block_size;
    for (std::uint32_t l = 0; l < L; ++l) {
        for (std::uint32_t kv = 0; kv < 2; ++kv) {
            const float* src_all = kv == 0 ? keys : values;
            for (std::uint32_t h = 0; h < H; ++h) {
                const float* src = src_all +
                                   (static_cast<std::size_t>(l) * H + h) * D;
                float* dst =
                    staging +
                    ((((static_cast<std::size_t>(l) * 2u + kv) * B + token) *
                          H +
                      h) *
                     D);
                std::memcpy(dst, src, static_cast<std::size_t>(D) * sizeof(float));
            }
        }
    }
}

void BlockCodec::compress_staging(const float* staging,
                                  std::uint8_t* block) const {
    if (!layout_.low_rank || staging == nullptr || block == nullptr) return;
    const std::uint32_t L = cfg_.num_layers;
    const std::uint32_t H = cfg_.num_kv_heads;
    const std::uint32_t D = cfg_.head_dim;
    const std::uint32_t B = cfg_.block_size;
    const std::uint32_t r = layout_.rank;
    std::vector<float> matrix(static_cast<std::size_t>(B) * D);
    std::vector<float> basis;
    std::vector<float> coeffs;
    std::vector<float> coeff_vec(r);

    for (std::uint32_t l = 0; l < L; ++l) {
        for (std::uint32_t kv = 0; kv < 2; ++kv) {
            for (std::uint32_t h = 0; h < H; ++h) {
                for (std::uint32_t t = 0; t < B; ++t) {
                    const float* src =
                        staging +
                        ((((static_cast<std::size_t>(l) * 2u + kv) * B + t) *
                              H +
                          h) *
                         D);
                    std::memcpy(matrix.data() +
                                    static_cast<std::size_t>(t) * D,
                                src, static_cast<std::size_t>(D) * sizeof(float));
                }
                low_rank_factorize(matrix.data(), B, D, r, basis, coeffs);
                const std::size_t base =
                    static_cast<std::size_t>(l) * layout_.layer_stride +
                    kv * layout_.layer_kv_stride +
                    static_cast<std::size_t>(h) * layout_.head_stride;
                std::uint8_t* bp = block + base;
                for (std::uint32_t k = 0; k < r; ++k) {
                    std::uint8_t* brow =
                        bp + static_cast<std::size_t>(k) *
                                 layout_.basis_row_stride;
                    encode_vector(
                        basis.data() + static_cast<std::size_t>(k) * D,
                        D, cfg_, brow,
                        layout_.basis_row_scale_bytes > 0
                            ? brow + layout_.basis_row_value_bytes
                            : nullptr);
                }
                for (std::uint32_t t = 0; t < B; ++t) {
                    for (std::uint32_t j = 0; j < r; ++j)
                        coeff_vec[j] =
                            coeffs[static_cast<std::size_t>(t) * r + j];
                    std::uint8_t* cp =
                        bp + layout_.basis_bytes_per_head +
                        static_cast<std::size_t>(t) * layout_.coeff_token_stride;
                    encode_vector(coeff_vec.data(), r, cfg_, cp,
                                  layout_.value_bytes_per_vec <
                                          layout_.coeff_token_stride
                                      ? cp + layout_.value_bytes_per_vec
                                      : nullptr);
                }
            }
        }
    }
}

void BlockCodec::decompress_to_staging(const std::uint8_t* block,
                                       std::uint32_t filled,
                                       float* staging) const {
    if (!layout_.low_rank || staging == nullptr) return;
    const std::size_t total = layout_.staging_floats;
    std::fill(staging, staging + total, 0.0f);
    if (block == nullptr) return;
    const std::uint32_t L = cfg_.num_layers;
    const std::uint32_t H = cfg_.num_kv_heads;
    const std::uint32_t D = cfg_.head_dim;
    const std::uint32_t B = cfg_.block_size;
    const std::uint32_t count = std::min(filled, B);
    std::vector<float> keys(static_cast<std::size_t>(L) * H * D);
    std::vector<float> values(static_cast<std::size_t>(L) * H * D);
    for (std::uint32_t t = 0; t < count; ++t) {
        decode_token(block, t, keys.data(), values.data());
        for (std::uint32_t l = 0; l < L; ++l) {
            for (std::uint32_t kv = 0; kv < 2; ++kv) {
                const float* src_all = kv == 0 ? keys.data() : values.data();
                for (std::uint32_t h = 0; h < H; ++h) {
                    const float* src =
                        src_all +
                        (static_cast<std::size_t>(l) * H + h) * D;
                    float* dst =
                        staging +
                        ((((static_cast<std::size_t>(l) * 2u + kv) * B + t) *
                              H +
                          h) *
                         D);
                    std::memcpy(dst, src,
                                static_cast<std::size_t>(D) * sizeof(float));
                }
            }
        }
    }
}

void low_rank_factorize(const float* matrix, std::uint32_t rows,
                        std::uint32_t cols, std::uint32_t rank,
                        std::vector<float>& basis,
                        std::vector<float>& coeffs) {
    basis.assign(static_cast<std::size_t>(rank) * cols, 0.0f);
    coeffs.assign(static_cast<std::size_t>(rows) * rank, 0.0f);
    if (matrix == nullptr || rows == 0 || cols == 0 || rank == 0 ||
        rank > cols)
        return;
    const int n = static_cast<int>(cols);
    std::vector<double> gram(static_cast<std::size_t>(n) * n, 0.0);
    for (std::uint32_t d1 = 0; d1 < cols; ++d1) {
        for (std::uint32_t d2 = d1; d2 < cols; ++d2) {
            double s = 0.0;
            for (std::uint32_t t = 0; t < rows; ++t) {
                s += static_cast<double>(
                         matrix[static_cast<std::size_t>(t) * cols + d1]) *
                     static_cast<double>(
                         matrix[static_cast<std::size_t>(t) * cols + d2]);
            }
            gram[static_cast<std::size_t>(d1) * n + d2] = s;
            gram[static_cast<std::size_t>(d2) * n + d1] = s;
        }
    }
    std::vector<double> evals;
    std::vector<double> vecs;
    jacobi_symmetric(gram, n, evals, vecs);
    std::vector<std::uint32_t> order(cols);
    for (std::uint32_t i = 0; i < cols; ++i) order[i] = i;
    std::sort(order.begin(), order.end(),
              [&evals](std::uint32_t a, std::uint32_t b) {
                  const double ea = evals[a];
                  const double eb = evals[b];
                  if (ea != eb) return ea > eb;
                  return a < b;
              });
    for (std::uint32_t k = 0; k < rank; ++k) {
        const std::uint32_t col = order[k];
        for (std::uint32_t d = 0; d < cols; ++d) {
            basis[static_cast<std::size_t>(k) * cols + d] =
                static_cast<float>(
                    vecs[static_cast<std::size_t>(d) * n + col]);
        }
    }
    for (std::uint32_t t = 0; t < rows; ++t) {
        for (std::uint32_t k = 0; k < rank; ++k) {
            double s = 0.0;
            for (std::uint32_t d = 0; d < cols; ++d) {
                s += static_cast<double>(
                         matrix[static_cast<std::size_t>(t) * cols + d]) *
                     static_cast<double>(
                         basis[static_cast<std::size_t>(k) * cols + d]);
            }
            coeffs[static_cast<std::size_t>(t) * rank + k] =
                static_cast<float>(s);
        }
    }
}

}  // namespace kvcache
}  // namespace runtime
}  // namespace qwan
