#include "adapter_emitter.hpp"

#include <algorithm>
#include <cmath>
#include <cstring>
#include <limits>
#include <set>
#include <string>

#include "checksum.hpp"
#include "tensor_placer.hpp"

namespace qwan {
namespace compiler {
namespace backend {

namespace {

constexpr std::uint16_t kAdapterKindMask = 0x003Fu;
constexpr std::uint16_t kAdapterFlagMask = 0x001Fu;
constexpr std::uint16_t kTargetFlagMask = 0x007Fu;
constexpr std::uint16_t kTargetInheritDefaults = 1u << 6;

bool validDtype(std::uint16_t d) { return d >= 1 && d <= 19; }

bool adapterUsesLora(std::uint16_t kind) { return kind == 0 || kind == 1; }

std::uint32_t scaleWidthForFormat(std::uint8_t fmt) {
    switch (fmt) {
        case kV3ScaleF32: return 4;
        case kV3ScaleF16: return 2;
        case kV3ScaleE8M0: return 1;
        default: return 0;
    }
}

std::uint32_t zeroWidthForFormat(std::uint8_t fmt) {
    switch (fmt) {
        case kV3ZeroI8: return 1;
        case kV3ZeroI16: return 2;
        case kV3ZeroI32: return 4;
        default: return 0;
    }
}

bool schemeAllowedForDtype(std::uint8_t scheme, std::uint16_t dtype) {
    switch (scheme) {
        case kV3QuantNone: return true;
        case kV3QuantBlockFP:
            return dtype == kV3DtypeI8 || dtype == kV3DtypeI16;
        case kV3QuantPerTensorAffine:
        case kV3QuantPerChannelAffine:
        case kV3QuantPerGroupAffine:
        case kV3QuantPerExpertAffine:
        case kV3QuantPerGroupSymmetric:
        case kV3QuantPerChannelSymmetric:
        case kV3QuantPerTensorSymmetric:
            return dtype == kV3DtypeI2 || dtype == kV3DtypeI3 ||
                   dtype == kV3DtypeI4 || dtype == kV3DtypeI8 ||
                   dtype == kV3DtypeI16;
        default:
            return false;
    }
}

bool schemeNeedsZero(std::uint8_t scheme) {
    return scheme >= kV3QuantPerTensorAffine &&
           scheme <= kV3QuantPerExpertAffine;
}

bool schemeIsSymmetric(std::uint8_t scheme) {
    return scheme >= kV3QuantPerGroupSymmetric &&
           scheme <= kV3QuantPerTensorSymmetric;
}

bool schemeNeedsScale(std::uint8_t scheme) { return scheme != kV3QuantNone; }

bool validScaleFormat(const std::uint8_t scheme, const std::uint8_t fmt) {
    if (scheme == kV3QuantNone) return fmt == 0;
    if (scheme == kV3QuantBlockFP) {
        return fmt == kV3ScaleF32 || fmt == kV3ScaleF16 ||
               fmt == kV3ScaleE8M0;
    }
    return fmt == kV3ScaleF32 || fmt == kV3ScaleF16;
}

bool validZeroFormat(const std::uint8_t scheme, const std::uint8_t fmt) {
    if (scheme == kV3QuantNone) return fmt == kV3ZeroNone;
    if (schemeNeedsZero(scheme)) {
        return fmt == kV3ZeroI8 || fmt == kV3ZeroI16 || fmt == kV3ZeroI32;
    }
    if (scheme == kV3QuantBlockFP) {
        return fmt == kV3ZeroNone || fmt == kV3ZeroI8 ||
               fmt == kV3ZeroI16 || fmt == kV3ZeroI32;
    }
    if (schemeIsSymmetric(scheme)) return fmt == kV3ZeroNone;
    return false;
}

float readFloatLe(const std::uint8_t* p) {
    const std::uint32_t bits = static_cast<std::uint32_t>(p[0]) |
                               (static_cast<std::uint32_t>(p[1]) << 8) |
                               (static_cast<std::uint32_t>(p[2]) << 16) |
                               (static_cast<std::uint32_t>(p[3]) << 24);
    float f = 0.0f;
    std::memcpy(&f, &bits, sizeof(f));
    return f;
}

float f16ToFloatLocal(std::uint16_t h) {
    const std::uint32_t sign = (static_cast<std::uint32_t>(h) & 0x8000u) << 16;
    std::uint32_t exp = (h >> 10) & 0x1Fu;
    std::uint32_t mant = h & 0x3FFu;
    std::uint32_t bits = 0;
    if (exp == 0) {
        if (mant == 0) {
            bits = sign;
        } else {
            exp = 1;
            while ((mant & 0x400u) == 0) {
                mant <<= 1;
                --exp;
            }
            mant &= 0x3FFu;
            bits = sign | ((exp + 127 - 15) << 23) | (mant << 13);
        }
    } else if (exp == 31) {
        bits = sign | 0x7F800000u | (mant << 13);
    } else {
        bits = sign | ((exp + 127 - 15) << 23) | (mant << 13);
    }
    float f = 0.0f;
    std::memcpy(&f, &bits, sizeof(f));
    return f;
}

bool zeroRepresentable(const std::uint8_t fmt, std::int32_t z) {
    switch (fmt) {
        case kV3ZeroI8: return z >= -128 && z <= 127;
        case kV3ZeroI16: return z >= -32768 && z <= 32767;
        case kV3ZeroI32: return true;
        default: return false;
    }
}

bool validateScaleBytes(const std::uint8_t fmt,
                        const std::vector<std::uint8_t>& bytes) {
    const std::uint32_t width = scaleWidthForFormat(fmt);
    if (width == 0 || bytes.empty() || (bytes.size() % width) != 0) return false;
    const std::size_t count = bytes.size() / width;
    for (std::size_t i = 0; i < count; ++i) {
        const std::uint8_t* p = bytes.data() + i * width;
        double v = 0.0;
        if (fmt == kV3ScaleF32) {
            const float f = readFloatLe(p);
            if (!(f > 0.0f) || !std::isfinite(f)) return false;
            v = f;
        } else if (fmt == kV3ScaleF16) {
            const std::uint16_t h = static_cast<std::uint16_t>(p[0]) |
                (static_cast<std::uint16_t>(p[1]) << 8);
            const std::uint32_t exp = (h >> 10) & 0x1Fu;
            if (exp == 0 || exp == 31) return false;
            const float f = f16ToFloatLocal(h);
            if (!(f > 0.0f) || !std::isfinite(f)) return false;
            v = f;
        } else if (fmt == kV3ScaleE8M0) {
            if (p[0] == 255) return false;
            v = 1.0;
        } else {
            return false;
        }
        if (!(v > 0.0)) return false;
    }
    return true;
}

bool validateZeroBytes(const std::uint8_t fmt,
                       const std::vector<std::uint8_t>& bytes) {
    const std::uint32_t width = zeroWidthForFormat(fmt);
    if (width == 0 || bytes.empty() || (bytes.size() % width) != 0) return false;
    const std::size_t count = bytes.size() / width;
    for (std::size_t i = 0; i < count; ++i) {
        const std::uint8_t* p = bytes.data() + i * width;
        std::int32_t z = 0;
        if (fmt == kV3ZeroI8) {
            z = static_cast<std::int8_t>(p[0]);
        } else if (fmt == kV3ZeroI16) {
            const std::uint16_t u = static_cast<std::uint16_t>(p[0]) |
                (static_cast<std::uint16_t>(p[1]) << 8);
            z = static_cast<std::int16_t>(u);
        } else if (fmt == kV3ZeroI32) {
            z = static_cast<std::int32_t>(
                static_cast<std::uint32_t>(p[0]) |
                (static_cast<std::uint32_t>(p[1]) << 8) |
                (static_cast<std::uint32_t>(p[2]) << 16) |
                (static_cast<std::uint32_t>(p[3]) << 24));
        } else {
            return false;
        }
        if (!zeroRepresentable(fmt, z)) return false;
    }
    return true;
}

bool validateEffectiveType(const V3Adapter& a, const V3AdapterTarget& t,
                           std::uint16_t& eff_dtype, std::uint8_t& eff_scheme,
                           std::uint8_t& eff_sf, std::uint8_t& eff_zf,
                           std::uint32_t& eff_qg) {
    const bool inherit = (t.flags & kTargetInheritDefaults) != 0 || t.dtype == 0;
    if (inherit) {
        eff_dtype = a.dtype;
        eff_scheme = a.quant_scheme;
        eff_sf = a.scale_format;
        eff_zf = a.zero_format;
        eff_qg = a.quant_group_size;
    } else {
        eff_dtype = t.dtype != 0 ? t.dtype : a.dtype;
        eff_scheme = t.quant_scheme;
        eff_sf = t.scale_format;
        eff_zf = t.zero_format;
        eff_qg = t.quant_group_size;
    }
    if (!validDtype(eff_dtype)) return false;
    if (eff_scheme > kV3QuantPerTensorSymmetric) return false;
    if (!schemeAllowedForDtype(eff_scheme, eff_dtype)) return false;
    if (!validScaleFormat(eff_scheme, eff_sf)) return false;
    if (!validZeroFormat(eff_scheme, eff_zf)) return false;
    if (eff_scheme == kV3QuantPerGroupAffine ||
        eff_scheme == kV3QuantPerGroupSymmetric ||
        eff_scheme == kV3QuantBlockFP) {
        if (eff_qg < 2 || eff_qg > 4096 ||
            (eff_qg & (eff_qg - 1u)) != 0) {
            return false;
        }
    } else if (eff_qg != 0) {
        return false;
    }
    return true;
}

} // namespace

bool prepareV3Adapters(std::vector<V3Adapter>& adapters,
                       const V3AdapterEmissionHooks& hooks,
                       Diagnostics& diagnostics) {
    if (adapters.empty()) return true;

    std::sort(adapters.begin(), adapters.end(),
              [](const V3Adapter& a, const V3Adapter& b) {
                  return bytesLess(a.name, b.name);
              });

    for (std::size_t i = 0; i < adapters.size(); ++i) {
        V3Adapter& a = adapters[i];
        if (a.name.empty()) {
            diagnostics.error("bad_adapter", "adapter name must be non-empty", 137);
            return false;
        }
        if (i > 0 && adapters[i - 1].name == a.name) {
            diagnostics.error("bad_adapter",
                              "duplicate adapter name '" + a.name + "'", 137);
            return false;
        }
        if ((a.flags & ~kAdapterFlagMask) != 0) {
            diagnostics.error("bad_adapter",
                              "adapter '" + a.name +
                              "' flags contain reserved bits", 137);
            return false;
        }
        if (a.kind > 5) {
            diagnostics.error("bad_adapter",
                              "adapter '" + a.name + "' has invalid kind", 137);
            return false;
        }
        if (hooks.prepare) {
            if (!hooks.prepare(a, diagnostics)) return false;
            if (diagnostics.hasErrors()) return false;
        }
        if (a.name.empty() || (a.flags & ~kAdapterFlagMask) != 0 ||
            a.kind > 5) {
            diagnostics.error("bad_adapter",
                              "adapter '" + a.name +
                              "' invalid after prepare hook", 137);
            return false;
        }
        if (a.rank > 256) {
            diagnostics.error("bad_adapter",
                              "adapter '" + a.name + "' rank exceeds 256", 137);
            return false;
        }
        if (a.alpha != 0.0f && (!std::isfinite(a.alpha) || !(a.alpha > 0.0f))) {
            diagnostics.error("bad_adapter",
                              "adapter '" + a.name + "' alpha must be finite > 0", 137);
            return false;
        }
        if (!std::isfinite(a.dropout) || a.dropout < 0.0f || a.dropout > 1.0f) {
            diagnostics.error("bad_adapter",
                              "adapter '" + a.name + "' dropout out of [0,1]", 137);
            return false;
        }
        if (a.quant_scheme > kV3QuantPerTensorSymmetric) {
            diagnostics.error("bad_adapter",
                              "adapter '" + a.name + "' invalid quant_scheme", 137);
            return false;
        }
        if (a.dtype != 0 && !validDtype(a.dtype)) {
            diagnostics.error("bad_adapter",
                              "adapter '" + a.name + "' invalid dtype", 137);
            return false;
        }
        if (a.targets.empty()) {
            diagnostics.error("bad_adapter",
                              "adapter '" + a.name + "' requires at least one target", 137);
            return false;
        }
        if (a.targets.size() > (1u << 20)) {
            diagnostics.error("limit_exceeded",
                              "adapter '" + a.name + "' target count too large", 137);
            return false;
        }
        for (V3AdapterTarget& t : a.targets) {
            if ((t.flags & ~kTargetFlagMask) != 0) {
                diagnostics.error("bad_adapter",
                                  "adapter '" + a.name +
                                  "' target flags contain reserved bits", 137);
                return false;
            }
            if (t.rank > 256) {
                diagnostics.error("bad_adapter",
                                  "adapter '" + a.name +
                                  "' target rank exceeds 256", 137);
                return false;
            }
            if (t.alpha != 0.0f &&
                (!std::isfinite(t.alpha) || !(t.alpha > 0.0f))) {
                diagnostics.error("bad_adapter",
                                  "adapter '" + a.name +
                                  "' target alpha must be finite > 0", 137);
                return false;
            }
            if (adapterUsesLora(a.kind)) {
                t.flags = static_cast<std::uint16_t>(t.flags | 1u);
                if (t.a_data.empty() || t.b_data.empty()) {
                    diagnostics.error("bad_adapter",
                                      "LoRA adapter '" + a.name +
                                      "' target requires A and B payloads", 137);
                    return false;
                }
            } else if (a.kind == 2) {
                if (t.a_data.empty() || !t.b_data.empty()) {
                    diagnostics.error("bad_adapter",
                                      "prefix adapter '" + a.name +
                                      "' requires A and forbids B", 137);
                    return false;
                }
            } else if (a.kind == 3) {
                if (t.a_data.empty()) {
                    diagnostics.error("bad_adapter",
                                      "control-vector adapter '" + a.name +
                                      "' requires A payload", 137);
                    return false;
                }
            } else if (a.kind == 4) {
                if (t.a_data.empty() || !t.b_data.empty()) {
                    diagnostics.error("bad_adapter",
                                      "embedding-patch adapter '" + a.name +
                                      "' requires A and forbids B", 137);
                    return false;
                }
            }
        }
        std::sort(a.targets.begin(), a.targets.end(),
                  [](const V3AdapterTarget& a1, const V3AdapterTarget& a2) {
                      if (a1.tensor_id != a2.tensor_id)
                          return a1.tensor_id < a2.tensor_id;
                      return a1.slot < a2.slot;
                  });
        for (std::size_t k = 1; k < a.targets.size(); ++k) {
            if (a.targets[k].tensor_id == a.targets[k - 1].tensor_id &&
                a.targets[k].slot == a.targets[k - 1].slot) {
                diagnostics.error("bad_adapter",
                                  "adapter '" + a.name +
                                  "' has duplicate target (tensor,slot)", 137);
                return false;
            }
        }
        if (a.dtype == 0) {
            std::uint16_t derived = 0;
            for (const V3AdapterTarget& t : a.targets) {
                if (t.dtype != 0 && validDtype(t.dtype)) {
                    derived = t.dtype;
                    break;
                }
            }
            a.dtype = derived != 0 ? static_cast<std::uint8_t>(derived)
                                   : static_cast<std::uint8_t>(kV3DtypeF32);
        }
    }

    // Derive the default LoRA rank from explicit adapter ranks (1 when any
    // LoRA adapter inherits without an explicit rank).
    bool any_lora = false;
    std::uint16_t max_rank = 0;
    for (const V3Adapter& a : adapters) {
        if (!adapterUsesLora(a.kind)) continue;
        any_lora = true;
        if (a.rank > max_rank) max_rank = a.rank;
        for (const V3AdapterTarget& t : a.targets)
            if (t.rank > max_rank) max_rank = t.rank;
    }
    if (any_lora && max_rank == 0) max_rank = 1;
    for (const V3Adapter& a : adapters) {
        if (!adapterUsesLora(a.kind)) continue;
        const std::uint16_t eff_rank = a.rank != 0 ? a.rank : max_rank;
        if (eff_rank < 1 || eff_rank > 256) {
            diagnostics.error("bad_adapter",
                              "adapter '" + a.name + "' LoRA rank invalid", 137);
            return false;
        }
        for (const V3AdapterTarget& t : a.targets) {
            const std::uint16_t tr =
                t.rank != 0 ? t.rank : eff_rank;
            if (tr < 1 || tr > 256) {
                diagnostics.error("bad_adapter",
                                  "adapter '" + a.name +
                                  "' target LoRA rank invalid", 137);
                return false;
            }
        }
    }
    std::uint64_t total_targets = 0;
    for (const V3Adapter& a : adapters) total_targets += a.targets.size();
    if (total_targets > (1ull << 20)) {
        diagnostics.error("limit_exceeded",
                          "total adapter targets exceed 2^20", 137);
        return false;
    }
    if (adapters.size() > (1u << 16)) {
        diagnostics.error("limit_exceeded",
                          "adapter count exceeds 2^16", 137);
        return false;
    }
    return true;
}

bool emitV3Adapters(std::vector<V3Adapter>& adapters,
                    const StringInterner& interner,
                    const std::vector<PlacedV3Tensor>* placed_tensors,
                    std::uint32_t model_config_crc32c,
                    std::uint32_t model_fingerprint,
                    std::uint64_t created_unix,
                    const V3AdapterEmissionHooks& hooks,
                    Diagnostics& diagnostics,
                    AdapterEmissionOutput& out) {
    out = AdapterEmissionOutput();
    if (adapters.empty()) return true;
    if (!interner.finalized()) {
        diagnostics.error("internal",
                          "string interner must be finalized before adapter emission",
                          136);
        return false;
    }

    std::sort(adapters.begin(), adapters.end(),
              [](const V3Adapter& a, const V3Adapter& b) {
                  return bytesLess(a.name, b.name);
              });

    bool any_lora = false;
    std::uint16_t max_rank = 0;
    std::uint16_t cfg_flags = 0;
    bool trained_metadata = false;
    for (const V3Adapter& a : adapters) {
        if (a.name.empty()) {
            diagnostics.error("bad_adapter", "adapter name must be non-empty", 137);
            return false;
        }
        switch (a.kind) {
            case 0: cfg_flags |= 1u << 0; break;
            case 1: cfg_flags |= 1u << 1; break;
            case 2: cfg_flags |= 1u << 2; break;
            case 3: cfg_flags |= 1u << 3; break;
            case 4: cfg_flags |= 1u << 4; break;
            case 5: trained_metadata = true; break;
            default:
                diagnostics.error("bad_adapter",
                                  "adapter '" + a.name + "' invalid kind", 137);
                return false;
        }
        if (a.kind >= 0 && a.kind <= 1) {
            any_lora = true;
            if (a.rank > max_rank) max_rank = a.rank;
        }
        if ((a.flags & (1u << 4)) != 0) trained_metadata = true;
        for (const V3AdapterTarget& t : a.targets) {
            if ((t.flags & (1u << 4)) != 0) trained_metadata = true;
        }
    }
    if (any_lora && max_rank == 0) max_rank = 1;
    if (trained_metadata) cfg_flags |= 1u << 5;
    const std::uint16_t default_rank = any_lora ? max_rank : 0;
    const float default_alpha = 1.0f;
    const float default_dropout = 0.0f;

    // The AdapterDirectory records are built as adapters are laid out.
    std::vector<std::uint8_t> dir_payload;
    dir_payload.reserve(adapters.size() * 128u);
    std::vector<std::uint8_t> data_payload;

    for (V3Adapter& a : adapters) {
        const std::uint32_t name_str = interner.idOf(a.name);
        if (name_str == 0 || name_str == UINT32_MAX) {
            diagnostics.error("bad_adapter",
                              "adapter name not interned: '" + a.name + "'", 137);
            return false;
        }
        if (a.targets.empty()) {
            diagnostics.error("bad_adapter",
                              "adapter '" + a.name + "' has no targets", 137);
            return false;
        }
        if (a.flags & ~kAdapterFlagMask) {
            diagnostics.error("bad_adapter",
                              "adapter '" + a.name + "' invalid flags", 137);
            return false;
        }
        std::sort(a.targets.begin(), a.targets.end(),
                  [](const V3AdapterTarget& x, const V3AdapterTarget& y) {
                      if (x.tensor_id != y.tensor_id)
                          return x.tensor_id < y.tensor_id;
                      return x.slot < y.slot;
                  });
        for (std::size_t k = 1; k < a.targets.size(); ++k) {
            if (a.targets[k].tensor_id == a.targets[k - 1].tensor_id &&
                a.targets[k].slot == a.targets[k - 1].slot) {
                diagnostics.error("bad_adapter",
                                  "adapter '" + a.name +
                                  "' duplicate target (tensor,slot)", 137);
                return false;
            }
        }

        const std::uint64_t base = data_payload.size();
        std::vector<std::uint8_t> region;

        struct TargetPlan {
            std::uint64_t a_off = 0;
            std::uint64_t b_off = 0;
            std::uint64_t scales_off = 0;
            std::uint64_t zp_off = 0;
            std::uint16_t eff_dtype = 0;
            std::uint8_t eff_scheme = 0;
            std::uint8_t eff_sf = 0;
            std::uint8_t eff_zf = 0;
            std::uint32_t eff_qg = 0;
            std::uint16_t eff_rank = 0;
            bool inherit = false;
        };
        std::vector<TargetPlan> plans(a.targets.size());

        if (a.dtype != 0 && !validDtype(a.dtype)) {
            diagnostics.error("bad_adapter",
                              "adapter '" + a.name + "' invalid dtype", 137);
            return false;
        }
        if (a.dtype == 0) {
            a.dtype = static_cast<std::uint8_t>(kV3DtypeF32);
        }

        if (a.data.empty()) {
            std::uint64_t local_cursor =
                detail::alignUp(static_cast<std::uint64_t>(a.targets.size()) * 96ull, 64ull);
            for (std::size_t ti = 0; ti < a.targets.size(); ++ti) {
                V3AdapterTarget& t = a.targets[ti];
                TargetPlan& p = plans[ti];
                if (t.tensor_id == UINT32_MAX) {
                    diagnostics.error("bad_adapter",
                                      "adapter '" + a.name +
                                      "' target tensor_id invalid", 137);
                    return false;
                }
                if (placed_tensors != nullptr) {
                    if (t.tensor_id >= placed_tensors->size()) {
                        diagnostics.error("bad_adapter",
                                          "adapter '" + a.name +
                                          "' target tensor ID out of range", 137);
                        return false;
                    }
                    const PlacedV3Tensor& pt = (*placed_tensors)[t.tensor_id];
                    if (adapterUsesLora(a.kind) && (t.flags & 1u) != 0 &&
                        (t.flags & (1u << 1)) == 0) {
                        if (pt.rank < 2) {
                            diagnostics.error("bad_adapter",
                                              "adapter '" + a.name +
                                              "' LoRA target tensor rank < 2", 137);
                            return false;
                        }
                        const std::uint64_t out_dim = pt.dims[pt.rank - 2];
                        const std::uint64_t in_dim = pt.dims[pt.rank - 1];
                        const std::uint16_t eff_rank =
                            t.rank != 0 ? t.rank
                                        : (a.rank != 0 ? a.rank : default_rank);
                        if (eff_rank < 1 || eff_rank > 256) {
                            diagnostics.error("bad_adapter",
                                              "adapter '" + a.name +
                                              "' effective rank invalid", 137);
                            return false;
                        }
                        p.eff_rank = eff_rank;
                        if (in_dim == 0 || out_dim == 0) {
                            diagnostics.error("bad_adapter",
                                              "adapter '" + a.name +
                                              "' target tensor dimensions zero", 137);
                            return false;
                        }
                        if (!validateEffectiveType(a, t, p.eff_dtype,
                                                   p.eff_scheme, p.eff_sf,
                                                   p.eff_zf, p.eff_qg)) {
                            diagnostics.error("bad_quant",
                                              "adapter '" + a.name +
                                              "' target quantization metadata invalid",
                                              137);
                            return false;
                        }
                        std::uint64_t elems_a = 0;
                        std::uint64_t elems_b = 0;
                        std::uint64_t expect_a = 0;
                        std::uint64_t expect_b = 0;
                        if (!checkedMul64(eff_rank, in_dim, elems_a) ||
                            !checkedMul64(out_dim, eff_rank, elems_b) ||
                            !dtypeStorageBytes(p.eff_dtype, elems_a, expect_a) ||
                            !dtypeStorageBytes(p.eff_dtype, elems_b, expect_b)) {
                            diagnostics.error("limit_exceeded",
                                              "adapter '" + a.name +
                                              "' LoRA patch size overflow", 137);
                            return false;
                        }
                        if (t.a_data.size() != expect_a ||
                            t.b_data.size() != expect_b) {
                            diagnostics.error("bad_adapter",
                                              "adapter '" + a.name +
                                              "' LoRA A/B size does not match target shape",
                                              137);
                            return false;
                        }
                    } else if (a.kind == 4) {
                        std::uint64_t expect = 0;
                        if (!dtypeStorageBytes(pt.dtype, pt.elem_count, expect)) {
                            diagnostics.error("bad_adapter",
                                              "adapter '" + a.name +
                                              "' embedding patch size overflow", 137);
                            return false;
                        }
                        if (t.a_data.size() != expect) {
                            diagnostics.error("bad_adapter",
                                              "adapter '" + a.name +
                                              "' embedding patch size mismatch", 137);
                            return false;
                        }
                    }
                }
                if (!validateEffectiveType(a, t, p.eff_dtype, p.eff_scheme,
                                           p.eff_sf, p.eff_zf, p.eff_qg)) {
                    diagnostics.error("bad_quant",
                                      "adapter '" + a.name +
                                      "' target quantization metadata invalid", 137);
                    return false;
                }
                p.inherit = (t.flags & kTargetInheritDefaults) != 0 ||
                            t.dtype == 0;
                if (schemeNeedsZero(p.eff_scheme)) {
                    if (t.scales_data.empty() || t.zp_data.empty()) {
                        diagnostics.error("bad_quant",
                                          "adapter '" + a.name +
                                          "' affine target requires scales and zero points",
                                          137);
                        return false;
                    }
                } else if (schemeIsSymmetric(p.eff_scheme)) {
                    if (t.scales_data.empty() || !t.zp_data.empty()) {
                        diagnostics.error("bad_quant",
                                          "adapter '" + a.name +
                                          "' symmetric target requires scales and no zero points",
                                          137);
                        return false;
                    }
                } else if (p.eff_scheme == kV3QuantBlockFP) {
                    if (t.scales_data.empty() ||
                        (p.eff_zf != kV3ZeroNone && t.zp_data.empty()) ||
                        (p.eff_zf == kV3ZeroNone && !t.zp_data.empty())) {
                        diagnostics.error("bad_quant",
                                          "adapter '" + a.name +
                                          "' block-fp scale/zero payload mismatch",
                                          137);
                        return false;
                    }
                } else {
                    if (!t.scales_data.empty() || !t.zp_data.empty()) {
                        diagnostics.error("bad_quant",
                                          "adapter '" + a.name +
                                          "' unquantized target carries scale/zero payload",
                                          137);
                        return false;
                    }
                }
                if (schemeNeedsScale(p.eff_scheme) &&
                    !validateScaleBytes(p.eff_sf, t.scales_data)) {
                    diagnostics.error("bad_quant",
                                      "adapter '" + a.name +
                                      "' scale payload invalid", 137);
                    return false;
                }
                if (!t.zp_data.empty() &&
                    !validateZeroBytes(p.eff_zf, t.zp_data)) {
                    diagnostics.error("bad_quant",
                                      "adapter '" + a.name +
                                      "' zero-point payload invalid", 137);
                    return false;
                }

                if (!t.a_data.empty()) {
                    local_cursor = detail::alignUp(local_cursor, 64ull);
                    p.a_off = local_cursor;
                    local_cursor += t.a_data.size();
                }
                if (!t.b_data.empty()) {
                    local_cursor = detail::alignUp(local_cursor, 64ull);
                    p.b_off = local_cursor;
                    local_cursor += t.b_data.size();
                }
                if (!t.scales_data.empty()) {
                    local_cursor = detail::alignUp(local_cursor, 64ull);
                    p.scales_off = local_cursor;
                    local_cursor += t.scales_data.size();
                }
                if (!t.zp_data.empty()) {
                    local_cursor = detail::alignUp(local_cursor, 64ull);
                    p.zp_off = local_cursor;
                    local_cursor += t.zp_data.size();
                }
            }
            const std::uint64_t region_size =
                detail::alignUp(local_cursor, 64ull);
            if (region_size > kQbinV3MaxSectionSize) {
                diagnostics.error("limit_exceeded",
                                  "adapter '" + a.name + "' region too large", 138);
                return false;
            }
            region.assign(static_cast<std::size_t>(region_size), 0);
            // Fill target table.
            for (std::size_t ti = 0; ti < a.targets.size(); ++ti) {
                const V3AdapterTarget& t = a.targets[ti];
                const TargetPlan& p = plans[ti];
                std::vector<std::uint8_t> rec;
                rec.reserve(96);
                detail::appendU32(rec, t.tensor_id);
                detail::appendU16(rec, t.rank);
                std::uint16_t tflags = t.flags;
                if (p.inherit) tflags |= kTargetInheritDefaults;
                if (p.eff_scheme != kV3QuantNone) tflags |= 1u << 3;
                if (!t.scales_data.empty()) tflags |= 1u << 2;
                detail::appendU16(rec, tflags);
                const float alpha_bits = t.alpha;
                std::uint32_t abits = 0;
                std::memcpy(&abits, &alpha_bits, sizeof(abits));
                detail::appendU32(rec, abits);
                if (p.inherit) {
                    rec.push_back(0);
                    rec.push_back(0);
                    rec.push_back(0);
                    rec.push_back(0);
                    detail::appendU32(rec, 0);
                } else {
                    rec.push_back(static_cast<std::uint8_t>(p.eff_dtype));
                    rec.push_back(p.eff_scheme);
                    rec.push_back(p.eff_sf);
                    rec.push_back(p.eff_zf);
                    detail::appendU32(rec, p.eff_qg);
                }
                detail::appendU32(rec, 0); // reserved0
                detail::appendU64(rec, p.a_off != 0 ? base + p.a_off : 0);
                detail::appendU64(rec, t.a_data.size());
                detail::appendU64(rec, p.b_off != 0 ? base + p.b_off : 0);
                detail::appendU64(rec, t.b_data.size());
                detail::appendU64(rec, p.scales_off != 0 ? base + p.scales_off : 0);
                detail::appendU64(rec, t.scales_data.size());
                detail::appendU64(rec, p.zp_off != 0 ? base + p.zp_off : 0);
                detail::appendU64(rec, t.zp_data.size());
                detail::appendU32(rec,
                    t.a_data.empty() ? 0u : crc32c(t.a_data.data(), t.a_data.size()));
                detail::appendU32(rec,
                    t.b_data.empty() ? 0u : crc32c(t.b_data.data(), t.b_data.size()));
                if (rec.size() != 96) {
                    diagnostics.error("internal", "adapter target record size mismatch", 138);
                    return false;
                }
                const std::size_t off = ti * 96u;
                if (off + rec.size() > region.size()) {
                    diagnostics.error("internal", "adapter target table overflow", 138);
                    return false;
                }
                std::memcpy(region.data() + off, rec.data(), rec.size());
                auto copyPatch = [&](const std::vector<std::uint8_t>& bytes,
                                     std::uint64_t local_off) {
                    if (bytes.empty()) return;
                    if (local_off + bytes.size() > region.size()) return;
                    std::memcpy(region.data() + static_cast<std::size_t>(local_off),
                                bytes.data(), bytes.size());
                };
                copyPatch(t.a_data, p.a_off);
                copyPatch(t.b_data, p.b_off);
                copyPatch(t.scales_data, p.scales_off);
                copyPatch(t.zp_data, p.zp_off);
            }
        } else {
            // Pre-serialized adapter region override.
            region = a.data;
            if (region.size() > kQbinV3MaxSectionSize) {
                diagnostics.error("limit_exceeded",
                                  "adapter '" + a.name + "' raw data too large", 138);
                return false;
            }
            // Keep raw bytes byte-identical; pad only for 64-byte region
            // alignment if needed.
            const std::uint64_t padded = detail::alignUp(region.size(), 64ull);
            region.resize(static_cast<std::size_t>(padded), 0);
        }

        const std::uint64_t region_size = region.size();
        if (base + region_size > kQbinV3MaxSectionSize) {
            diagnostics.error("limit_exceeded",
                              "AdapterData payload exceeds 2^46 - 1", 138);
            return false;
        }
        data_payload.insert(data_payload.end(), region.begin(), region.end());
        const std::uint32_t region_crc = crc32c(region.data(), region.size());

        // AdapterDesc record (128 bytes).
        std::vector<std::uint8_t> drec;
        drec.reserve(128);
        detail::appendU32(drec, static_cast<std::uint32_t>(dir_payload.size() / 128));
        detail::appendU32(drec, name_str);
        detail::appendU16(drec, a.kind);
        detail::appendU16(drec, a.flags);
        detail::appendU16(drec, a.rank);
        detail::appendU16(drec, 0);
        float ad_alpha = a.alpha;
        float ad_dropout = a.dropout;
        std::uint32_t abits = 0;
        std::uint32_t dbits = 0;
        std::memcpy(&abits, &ad_alpha, sizeof(abits));
        std::memcpy(&dbits, &ad_dropout, sizeof(dbits));
        detail::appendU32(drec, abits);
        detail::appendU32(drec, dbits);
        detail::appendU32(drec, static_cast<std::uint32_t>(a.targets.size()));
        drec.push_back(a.quant_scheme);
        drec.push_back(a.dtype);
        drec.push_back(a.scale_format);
        drec.push_back(a.zero_format);
        detail::appendU32(drec, a.quant_group_size);
        detail::appendU32(drec, 0);
        detail::appendU64(drec, base);
        detail::appendU64(drec, region_size);
        detail::appendU32(drec, region_crc);
        detail::appendU32(drec, 0);
        while (drec.size() < 128) drec.push_back(0);
        if (drec.size() != 128) {
            diagnostics.error("internal", "adapter descriptor record size mismatch", 137);
            return false;
        }
        dir_payload.insert(dir_payload.end(), drec.begin(), drec.end());

        if (hooks.placed) {
            hooks.placed(a, base, region_size, diagnostics);
            if (diagnostics.hasErrors()) return false;
        }
    }

    if (dir_payload.size() != adapters.size() * 128u) {
        diagnostics.error("internal", "adapter directory size mismatch", 137);
        return false;
    }

    const std::uint32_t data_crc = crc32c(data_payload.data(), data_payload.size());
    // AdapterConfig payload (64 bytes).
    std::vector<std::uint8_t>& cfg = out.config_payload;
    cfg.reserve(64);
    cfg.insert(cfg.end(), {'Q', 'A', 'D', 'C'});
    detail::appendU16(cfg, 1);
    detail::appendU16(cfg, cfg_flags);
    detail::appendU32(cfg, static_cast<std::uint32_t>(adapters.size()));
    detail::appendU32(cfg, model_config_crc32c);
    detail::appendU32(cfg, model_fingerprint);
    detail::appendU16(cfg, default_rank);
    detail::appendU16(cfg, 0);
    std::uint32_t alpha_bits = 0;
    std::uint32_t dropout_bits = 0;
    std::memcpy(&alpha_bits, &default_alpha, sizeof(alpha_bits));
    std::memcpy(&dropout_bits, &default_dropout, sizeof(dropout_bits));
    detail::appendU32(cfg, alpha_bits);
    detail::appendU32(cfg, dropout_bits);
    detail::appendU64(cfg, data_payload.size());
    detail::appendU32(cfg, data_crc);
    detail::appendU32(cfg, 0);
    detail::appendU64(cfg, created_unix);
    detail::appendU64(cfg, 0);
    if (cfg.size() != 64) {
        diagnostics.error("internal", "adapter config record size mismatch", 136);
        return false;
    }

    out.emitted = true;
    out.adapter_count = static_cast<std::uint32_t>(adapters.size());
    out.config_flags = cfg_flags;
    out.default_rank = default_rank;
    out.default_alpha = default_alpha;
    out.default_dropout = default_dropout;
    out.config_payload = std::move(cfg);
    out.dir_payload = std::move(dir_payload);
    out.data_payload = std::move(data_payload);
    return true;
}

} // namespace backend
} // namespace compiler
} // namespace qwan
