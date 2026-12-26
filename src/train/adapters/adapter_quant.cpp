#include "adapter_quant.hpp"

#include <algorithm>
#include <cmath>
#include <cstring>
#include <limits>

namespace qwan {
namespace train {
namespace adapters {

namespace {

bool set_err(std::string* error, const std::string& msg) {
    if (error) *error = msg;
    return false;
}

bool finite_f(float v) { return std::isfinite(static_cast<double>(v)) != 0; }

uint64_t scale_count_for(dense::QuantFormat fmt, dense::QuantGranularity gran,
                         uint64_t rows, uint64_t cols, std::string* error) {
    (void)fmt;
    switch (gran) {
        case dense::QuantGranularity::PerTensor: return 1;
        case dense::QuantGranularity::PerRow: return rows;
        case dense::QuantGranularity::PerColumn: return cols;
    }
    set_err(error, "adapter quant: unknown granularity");
    return 0;
}

size_t data_bytes_for(dense::QuantFormat fmt, uint64_t rows, uint64_t cols,
                      bool& overflow) {
    overflow = false;
    if (rows != 0 && cols > std::numeric_limits<uint64_t>::max() / rows) {
        overflow = true;
        return 0;
    }
    const uint64_t elems = rows * cols;
    if (fmt == dense::QuantFormat::Int8) {
        if (elems > std::numeric_limits<size_t>::max()) {
            overflow = true;
            return 0;
        }
        return static_cast<size_t>(elems);
    }
    if (fmt == dense::QuantFormat::Int4) {
        const uint64_t bytes = (elems + 1) / 2;
        if (bytes > std::numeric_limits<size_t>::max()) {
            overflow = true;
            return 0;
        }
        return static_cast<size_t>(bytes);
    }
    overflow = true;
    return 0;
}

int32_t raw_value_at(const uint8_t* data, dense::QuantFormat fmt, uint64_t idx) {
    if (fmt == dense::QuantFormat::Int8) {
        return static_cast<int32_t>(
            reinterpret_cast<const int8_t*>(data)[static_cast<size_t>(idx)]);
    }
    const uint8_t byte = data[static_cast<size_t>(idx / 2)];
    const uint8_t nib = (idx & 1u) ? static_cast<uint8_t>(byte >> 4)
                                   : static_cast<uint8_t>(byte & 0x0Fu);
    return nib >= 8 ? static_cast<int32_t>(nib) - 16 : static_cast<int32_t>(nib);
}

void write_raw_value(std::vector<uint8_t>& data, dense::QuantFormat fmt,
                     uint64_t idx, int32_t value) {
    if (fmt == dense::QuantFormat::Int8) {
        data[static_cast<size_t>(idx)] = static_cast<uint8_t>(
            static_cast<int8_t>(value));
        return;
    }
    const uint8_t nib = static_cast<uint8_t>(value & 0x0F);
    uint8_t& byte = data[static_cast<size_t>(idx / 2)];
    if (idx & 1u) {
        byte = static_cast<uint8_t>((byte & 0x0F) | (nib << 4));
    } else {
        byte = static_cast<uint8_t>((byte & 0xF0) | nib);
    }
}

uint64_t matrix_scale_index(dense::QuantGranularity gran, uint64_t rows,
                            uint64_t cols, uint64_t r, uint64_t c) {
    (void)rows;
    (void)cols;
    switch (gran) {
        case dense::QuantGranularity::PerTensor: return 0;
        case dense::QuantGranularity::PerRow: return r;
        case dense::QuantGranularity::PerColumn: return c;
    }
    return 0;
}

int qmax_for(dense::QuantFormat fmt) {
    return fmt == dense::QuantFormat::Int4 ? 7 : 127;
}

struct EffectiveEntry {
    const Adapter* adapter = nullptr;
    const AdapterTarget* target = nullptr;
    float coeff = 0.0f;
};

bool collect_entries(const AdapterStack& stack, const std::string& module,
                     float stack_scale, std::vector<EffectiveEntry>& out,
                     std::string* error) {
    out.clear();
    if (!finite_f(stack_scale)) {
        return set_err(error, "adapter merge: stack_scale must be finite");
    }
    for (const AdapterApplication& app : stack.entries) {
        if (app.adapter == nullptr) {
            continue;
        }
        if (!finite_f(app.weight)) {
            return set_err(error, "adapter merge: entry weight must be finite");
        }
        const AdapterTarget* t = app.adapter->find_target_ptr(module);
        if (t == nullptr) continue;
        if (!app.adapter->enabled() || app.weight == 0.0f) continue;
        if (!app.adapter->validate(error)) return false;
        EffectiveEntry e;
        e.adapter = app.adapter;
        e.target = t;
        e.coeff = static_cast<float>(
            static_cast<double>(stack_scale) * static_cast<double>(app.weight) *
            static_cast<double>(app.adapter->scale()));
        if (!finite_f(e.coeff)) {
            return set_err(error, "adapter merge: effective scale overflow");
        }
        out.push_back(e);
    }
    return true;
}

void add_low_rank_delta(float* out, uint64_t in, uint64_t outdim,
                        const EffectiveEntry& e, float factor) {
    const AdapterTarget& t = *e.target;
    const uint64_t r = e.adapter->rank();
    const double c = static_cast<double>(factor) * static_cast<double>(e.coeff);
    for (uint64_t o = 0; o < outdim; ++o) {
        for (uint64_t i = 0; i < in; ++i) {
            double acc = 0.0;
            for (uint64_t k = 0; k < r; ++k) {
                acc += static_cast<double>(t.b[o * r + k]) *
                       static_cast<double>(t.a[k * in + i]);
            }
            out[o * in + i] += static_cast<float>(c * acc);
        }
    }
}

bool apply_sequential_merge(const std::vector<EffectiveEntry>& entries,
                            const float* base_weight, uint64_t in, uint64_t out,
                            float direction, std::vector<float>& out_weight,
                            std::string* error) {
    // Only square layers can be chained; delta_k is applied in entry order on
    // the residual stream: W <- (I + direction * D_k) W.
    for (const EffectiveEntry& e : entries) {
        if (e.target->in_features != out || e.target->out_features != out ||
            in != out) {
            return set_err(error,
                           "adapter merge: sequential composition requires square "
                           "compatible targets");
        }
    }
    std::vector<float> cur(base_weight, base_weight + out * in);
    std::vector<float> next(out * in, 0.0f);
    for (const EffectiveEntry& e : entries) {
        // D = coeff * B * A  [out, out]
        std::vector<float> d(static_cast<size_t>(out * out), 0.0f);
        const uint64_t r = e.adapter->rank();
        const double c = static_cast<double>(direction) *
                         static_cast<double>(e.coeff);
        const AdapterTarget& t = *e.target;
        for (uint64_t o = 0; o < out; ++o) {
            for (uint64_t i = 0; i < out; ++i) {
                double acc = 0.0;
                for (uint64_t k = 0; k < r; ++k) {
                    acc += static_cast<double>(t.b[o * r + k]) *
                           static_cast<double>(t.a[k * out + i]);
                }
                d[o * out + i] = static_cast<float>(c * acc);
            }
        }
        // next = cur + D * cur
        for (uint64_t o = 0; o < out; ++o) {
            for (uint64_t j = 0; j < in; ++j) {
                double acc = 0.0;
                for (uint64_t p = 0; p < out; ++p) {
                    acc += static_cast<double>(d[o * out + p]) *
                           static_cast<double>(cur[p * in + j]);
                }
                next[o * in + j] = cur[o * in + j] + static_cast<float>(acc);
            }
        }
        cur.swap(next);
    }
    out_weight = std::move(cur);
    return true;
}

}  // namespace

void OwnedQuantMatrix::clear() {
    format = dense::QuantFormat::Int8;
    granularity = dense::QuantGranularity::PerRow;
    rows = 0;
    cols = 0;
    data.clear();
    scales.clear();
    zero_points.clear();
}

dense::QuantMatrix OwnedQuantMatrix::view() const {
    dense::QuantMatrix m;
    m.data = data.empty() ? nullptr : data.data();
    m.format = format;
    m.granularity = granularity;
    m.rows = static_cast<int64_t>(rows);
    m.cols = static_cast<int64_t>(cols);
    m.scales = scales.empty() ? nullptr : scales.data();
    m.zero_points = zero_points.empty() ? nullptr : zero_points.data();
    return m;
}

bool validate_quant_matrix(const dense::QuantMatrix& m, std::string* error) {
    if (m.rows <= 0 || m.cols <= 0) {
        return set_err(error, "adapter quant: rows/cols must be positive");
    }
    if (m.format != dense::QuantFormat::Int8 &&
        m.format != dense::QuantFormat::Int4) {
        return set_err(error, "adapter quant: unsupported quant format");
    }
    const uint64_t rows = static_cast<uint64_t>(m.rows);
    const uint64_t cols = static_cast<uint64_t>(m.cols);
    if (rows > std::numeric_limits<uint32_t>::max() ||
        cols > std::numeric_limits<uint32_t>::max()) {
        return set_err(error, "adapter quant: matrix dimensions exceed u32");
    }
    bool overflow = false;
    const size_t need = data_bytes_for(m.format, rows, cols, overflow);
    if (overflow || m.data == nullptr) {
        return set_err(error, "adapter quant: missing/overflowing quant data");
    }
    (void)need;
    if (m.scales == nullptr) {
        return set_err(error, "adapter quant: scales are required");
    }
    const uint64_t sc =
        scale_count_for(m.format, m.granularity, rows, cols, error);
    if (sc == 0) return false;
    for (uint64_t i = 0; i < sc; ++i) {
        if (!finite_f(m.scales[i]) || m.scales[i] == 0.0f) {
            return set_err(error, "adapter quant: scales must be finite and nonzero");
        }
    }
    if (m.zero_points != nullptr) {
        for (uint64_t i = 0; i < sc; ++i) {
            if (!finite_f(m.zero_points[i])) {
                return set_err(error, "adapter quant: non-finite zero point");
            }
        }
    }
    if (error) error->clear();
    return true;
}

float quant_dequant_at(const dense::QuantMatrix& m, uint64_t r, uint64_t c) {
    const uint64_t idx = r * static_cast<uint64_t>(m.cols) + c;
    const int32_t raw = raw_value_at(static_cast<const uint8_t*>(m.data),
                                     m.format, idx);
    const uint64_t si = matrix_scale_index(
        m.granularity, static_cast<uint64_t>(m.rows),
        static_cast<uint64_t>(m.cols), r, c);
    const double zp = m.zero_points == nullptr
                          ? 0.0
                          : static_cast<double>(m.zero_points[si]);
    return static_cast<float>(
        (static_cast<double>(raw) - zp) * static_cast<double>(m.scales[si]));
}

bool dequantize_matrix_to_f32(const dense::QuantMatrix& m,
                              std::vector<float>& out, std::string* error) {
    if (!validate_quant_matrix(m, error)) return false;
    const uint64_t rows = static_cast<uint64_t>(m.rows);
    const uint64_t cols = static_cast<uint64_t>(m.cols);
    out.assign(static_cast<size_t>(rows * cols), 0.0f);
    for (uint64_t r = 0; r < rows; ++r) {
        for (uint64_t c = 0; c < cols; ++c) {
            out[static_cast<size_t>(r * cols + c)] = quant_dequant_at(m, r, c);
        }
    }
    if (error) error->clear();
    return true;
}

bool quantize_f32_to_matrix(const float* src, uint64_t rows, uint64_t cols,
                            dense::QuantFormat format,
                            dense::QuantGranularity granularity,
                            OwnedQuantMatrix& out, std::string* error) {
    out.clear();
    if (src == nullptr || rows == 0 || cols == 0) {
        return set_err(error, "adapter quant: invalid source matrix");
    }
    if (format != dense::QuantFormat::Int8 &&
        format != dense::QuantFormat::Int4) {
        return set_err(error, "adapter quant: unsupported quant format");
    }
    for (uint64_t i = 0; i < rows * cols; ++i) {
        if (!finite_f(src[i])) {
            return set_err(error, "adapter quant: non-finite source value");
        }
    }
    uint64_t sc = 0;
    switch (granularity) {
        case dense::QuantGranularity::PerTensor: sc = 1; break;
        case dense::QuantGranularity::PerRow: sc = rows; break;
        case dense::QuantGranularity::PerColumn: sc = cols; break;
        default: return set_err(error, "adapter quant: unknown granularity");
    }
    const double qmax = static_cast<double>(qmax_for(format));
    out.scales.assign(static_cast<size_t>(sc), 1.0f);
    out.zero_points.assign(static_cast<size_t>(sc), 0.0f);
    for (uint64_t g = 0; g < sc; ++g) {
        double max_abs = 0.0;
        for (uint64_t r = 0; r < rows; ++r) {
            for (uint64_t c = 0; c < cols; ++c) {
                if (matrix_scale_index(granularity, rows, cols, r, c) != g) continue;
                max_abs = std::max(
                    max_abs,
                    std::fabs(static_cast<double>(src[r * cols + c])));
            }
        }
        const double scale = max_abs > 0.0 ? max_abs / qmax : 1.0;
        out.scales[static_cast<size_t>(g)] = static_cast<float>(scale);
    }
    bool overflow = false;
    const size_t bytes = data_bytes_for(format, rows, cols, overflow);
    if (overflow) {
        return set_err(error, "adapter quant: matrix too large");
    }
    out.data.assign(bytes, 0);
    const int qmax_i = qmax_for(format);
    const int qmin_i = format == dense::QuantFormat::Int4 ? -8 : -128;
    for (uint64_t r = 0; r < rows; ++r) {
        for (uint64_t c = 0; c < cols; ++c) {
            const uint64_t idx = r * cols + c;
            const uint64_t si = matrix_scale_index(granularity, rows, cols, r, c);
            const double scale = static_cast<double>(out.scales[si]);
            double qv = static_cast<double>(src[idx]) / scale;
            long q = std::lround(qv);
            if (q > qmax_i) q = qmax_i;
            if (q < qmin_i) q = qmin_i;
            write_raw_value(out.data, format, idx, static_cast<int32_t>(q));
        }
    }
    out.format = format;
    out.granularity = granularity;
    out.rows = rows;
    out.cols = cols;
    if (error) error->clear();
    return true;
}

bool merge_stack_into_f32(const AdapterStack& stack, const std::string& module,
                          const float* base_weight, uint64_t in_features,
                          uint64_t out_features, float stack_scale,
                          std::vector<float>& out_weight, std::string* error) {
    if (base_weight == nullptr || in_features == 0 || out_features == 0) {
        return set_err(error, "adapter merge: invalid base weight/dimensions");
    }
    if (in_features > std::numeric_limits<uint64_t>::max() / out_features) {
        return set_err(error, "adapter merge: weight size overflow");
    }
    std::vector<EffectiveEntry> entries;
    if (!collect_entries(stack, module, stack_scale, entries, error)) return false;
    for (const EffectiveEntry& e : entries) {
        if (e.target->in_features != in_features ||
            e.target->out_features != out_features) {
            return set_err(error, "adapter merge: target shape does not match base");
        }
        for (float v : e.target->a) {
            if (!finite_f(v)) return set_err(error, "adapter merge: non-finite A");
        }
        for (float v : e.target->b) {
            if (!finite_f(v)) return set_err(error, "adapter merge: non-finite B");
        }
    }
    out_weight.assign(base_weight, base_weight + out_features * in_features);
    if (entries.empty()) return true;
    if (stack.composition == AdapterComposition::Sequential) {
        return apply_sequential_merge(entries, base_weight, in_features,
                                      out_features, 1.0f, out_weight, error);
    }
    for (const EffectiveEntry& e : entries) {
        add_low_rank_delta(out_weight.data(), in_features, out_features, e, 1.0f);
    }
    if (error) error->clear();
    return true;
}

bool unmerge_stack_from_f32(const AdapterStack& stack, const std::string& module,
                            const float* merged_weight, uint64_t in_features,
                            uint64_t out_features, float stack_scale,
                            std::vector<float>& out_weight, std::string* error) {
    if (merged_weight == nullptr || in_features == 0 || out_features == 0) {
        return set_err(error, "adapter merge: invalid merged weight/dimensions");
    }
    if (in_features > std::numeric_limits<uint64_t>::max() / out_features) {
        return set_err(error, "adapter merge: weight size overflow");
    }
    std::vector<EffectiveEntry> entries;
    if (!collect_entries(stack, module, stack_scale, entries, error)) return false;
    for (const EffectiveEntry& e : entries) {
        if (e.target->in_features != in_features ||
            e.target->out_features != out_features) {
            return set_err(error, "adapter merge: target shape does not match base");
        }
    }
    if (stack.composition == AdapterComposition::Sequential) {
        return set_err(error,
                       "adapter merge: sequential unmerge is not defined; remove "
                       "adapters in reverse order with direct base weights");
    }
    out_weight.assign(merged_weight, merged_weight + out_features * in_features);
    for (const EffectiveEntry& e : entries) {
        add_low_rank_delta(out_weight.data(), in_features, out_features, e, -1.0f);
    }
    if (error) error->clear();
    return true;
}

bool merge_stack_into_quantized(const AdapterStack& stack,
                                const std::string& module,
                                const dense::QuantMatrix& base,
                                dense::QuantFormat format,
                                dense::QuantGranularity granularity,
                                float stack_scale, OwnedQuantMatrix& out,
                                std::string* error) {
    if (!validate_quant_matrix(base, error)) return false;
    const uint64_t rows = static_cast<uint64_t>(base.rows);
    const uint64_t cols = static_cast<uint64_t>(base.cols);
    std::vector<float> base_f32;
    if (!dequantize_matrix_to_f32(base, base_f32, error)) return false;
    std::vector<float> merged;
    if (!merge_stack_into_f32(stack, module, base_f32.data(), cols, rows,
                              stack_scale, merged, error)) {
        return false;
    }
    return quantize_f32_to_matrix(merged.data(), rows, cols, format, granularity,
                                  out, error);
}

bool unmerge_stack_from_quantized(const AdapterStack& stack,
                                  const std::string& module,
                                  const dense::QuantMatrix& merged,
                                  dense::QuantFormat format,
                                  dense::QuantGranularity granularity,
                                  float stack_scale, OwnedQuantMatrix& out,
                                  std::string* error) {
    if (!validate_quant_matrix(merged, error)) return false;
    const uint64_t rows = static_cast<uint64_t>(merged.rows);
    const uint64_t cols = static_cast<uint64_t>(merged.cols);
    std::vector<float> merged_f32;
    if (!dequantize_matrix_to_f32(merged, merged_f32, error)) return false;
    std::vector<float> base_f32;
    if (!unmerge_stack_from_f32(stack, module, merged_f32.data(), cols, rows,
                                stack_scale, base_f32, error)) {
        return false;
    }
    return quantize_f32_to_matrix(base_f32.data(), rows, cols, format,
                                  granularity, out, error);
}

}  // namespace adapters
}  // namespace train
}  // namespace qwan
