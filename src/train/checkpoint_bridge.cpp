#include "checkpoint_bridge.hpp"

#include "checksum.hpp"

#include <algorithm>
#include <cmath>
#include <cstring>
#include <fstream>
#include <initializer_list>
#include <limits>
#include <set>

namespace qwan::train {

namespace {

constexpr uint32_t kKindMetadata = 1;
constexpr uint32_t kSectionFlagRequired = 1u;
constexpr uint32_t kSectionFlagBlob = 2u;
constexpr uint32_t kAlignment = 64;

uint64_t align64(uint64_t x) { return (x + 63ULL) & ~63ULL; }

void put_u8(std::vector<uint8_t>& b, size_t off, uint8_t v) { b[off] = v; }

void put_u16(std::vector<uint8_t>& b, size_t off, uint16_t v) {
    b[off] = static_cast<uint8_t>(v & 0xFFu);
    b[off + 1] = static_cast<uint8_t>((v >> 8) & 0xFFu);
}

void put_u32(std::vector<uint8_t>& b, size_t off, uint32_t v) {
    for (int i = 0; i < 4; ++i) {
        b[off + static_cast<size_t>(i)] = static_cast<uint8_t>((v >> (8 * i)) & 0xFFu);
    }
}

void put_u64(std::vector<uint8_t>& b, size_t off, uint64_t v) {
    for (int i = 0; i < 8; ++i) {
        b[off + static_cast<size_t>(i)] = static_cast<uint8_t>((v >> (8 * i)) & 0xFFu);
    }
}

uint16_t get_u16(const std::vector<uint8_t>& b, size_t off) {
    return static_cast<uint16_t>(b[off] | (static_cast<uint16_t>(b[off + 1]) << 8));
}

uint32_t get_u32(const std::vector<uint8_t>& b, size_t off) {
    uint32_t v = 0;
    for (int i = 0; i < 4; ++i) {
        v |= static_cast<uint32_t>(b[off + static_cast<size_t>(i)]) << (8 * i);
    }
    return v;
}

uint64_t get_u64(const std::vector<uint8_t>& b, size_t off) {
    uint64_t v = 0;
    for (int i = 0; i < 8; ++i) {
        v |= static_cast<uint64_t>(b[off + static_cast<size_t>(i)]) << (8 * i);
    }
    return v;
}

uint32_t float_bits(float f) {
    uint32_t bits = 0;
    std::memcpy(&bits, &f, sizeof(bits));
    return bits;
}

float bits_float(uint32_t bits) {
    float f = 0.0f;
    std::memcpy(&f, &bits, sizeof(f));
    return f;
}

void w8(std::vector<uint8_t>& b, uint8_t v) { b.push_back(v); }

void w16(std::vector<uint8_t>& b, uint16_t v) {
    b.push_back(static_cast<uint8_t>(v & 0xFFu));
    b.push_back(static_cast<uint8_t>((v >> 8) & 0xFFu));
}

void w32(std::vector<uint8_t>& b, uint32_t v) {
    for (int i = 0; i < 4; ++i) {
        b.push_back(static_cast<uint8_t>((v >> (8 * i)) & 0xFFu));
    }
}

void w64(std::vector<uint8_t>& b, uint64_t v) {
    for (int i = 0; i < 8; ++i) {
        b.push_back(static_cast<uint8_t>((v >> (8 * i)) & 0xFFu));
    }
}

void wf32(std::vector<uint8_t>& b, float f) { w32(b, float_bits(f)); }

void wstr(std::vector<uint8_t>& b, const std::string& s) {
    w32(b, static_cast<uint32_t>(s.size()));
    b.insert(b.end(), s.begin(), s.end());
}

struct Reader {
    const uint8_t* data = nullptr;
    size_t size = 0;
    size_t pos = 0;
    bool ok = true;

    Reader(const uint8_t* d, size_t n) : data(d), size(n) {}

    bool need(size_t n) {
        if (!ok || n > size - pos) {
            ok = false;
            return false;
        }
        return true;
    }
    uint8_t u8() {
        if (!need(1)) {
            return 0;
        }
        return data[pos++];
    }
    uint16_t u16() {
        if (!need(2)) {
            return 0;
        }
        uint16_t v = static_cast<uint16_t>(data[pos] | (static_cast<uint16_t>(data[pos + 1]) << 8));
        pos += 2;
        return v;
    }
    uint32_t u32() {
        if (!need(4)) {
            return 0;
        }
        uint32_t v = 0;
        for (int i = 0; i < 4; ++i) {
            v |= static_cast<uint32_t>(data[pos + static_cast<size_t>(i)]) << (8 * i);
        }
        pos += 4;
        return v;
    }
    uint64_t u64() {
        if (!need(8)) {
            return 0;
        }
        uint64_t v = 0;
        for (int i = 0; i < 8; ++i) {
            v |= static_cast<uint64_t>(data[pos + static_cast<size_t>(i)]) << (8 * i);
        }
        pos += 8;
        return v;
    }
    float f32() { return bits_float(u32()); }
    std::string str() {
        const uint32_t len = u32();
        if (!ok || !need(len)) {
            return std::string();
        }
        std::string s(reinterpret_cast<const char*>(data + pos), len);
        pos += len;
        return s;
    }
    bool at_end() const { return pos == size; }
};

struct SectionPayload {
    uint32_t id = 0;
    std::vector<uint8_t> payload;
};

bool build_metadata_section(const CheckpointState& st, std::vector<uint8_t>& out,
                            std::string* error) {
    out.clear();
    w32(out, 1);  // metadata payload version
    w64(out, st.step);
    w64(out, st.epoch);
    if (st.metadata.size() > 0xFFFFFFFFULL) {
        if (error) *error = "checkpoint: too many metadata entries";
        return false;
    }
    w32(out, static_cast<uint32_t>(st.metadata.size()));
    for (const auto& kv : st.metadata) {
        if (kv.first.size() > 0xFFFFFFFFULL || kv.second.size() > 0xFFFFFFFFULL) {
            if (error) *error = "checkpoint: metadata string too long";
            return false;
        }
        wstr(out, kv.first);
        wstr(out, kv.second);
    }
    return true;
}

bool build_optimizer_section(const CheckpointState& st, std::vector<uint8_t>& out,
                             std::string* error) {
    std::string cfg_err;
    if (!validate_optimizer_config(st.optimizer, &cfg_err)) {
        if (error) *error = "checkpoint: " + cfg_err;
        return false;
    }
    if (st.optimizer_states.size() > 0xFFFFFFFFULL) {
        if (error) *error = "checkpoint: too many optimizer states";
        return false;
    }
    out.clear();
    w32(out, 1);  // optimizer payload version
    w32(out, static_cast<uint32_t>(st.optimizer.type));
    w8(out, st.optimizer.nesterov ? 1 : 0);
    w8(out, st.optimizer.decouple_weight_decay ? 1 : 0);
    w16(out, 0);
    wf32(out, st.optimizer.lr);
    wf32(out, st.optimizer.momentum);
    wf32(out, st.optimizer.weight_decay);
    wf32(out, st.optimizer.beta1);
    wf32(out, st.optimizer.beta2);
    wf32(out, st.optimizer.eps);
    wf32(out, st.optimizer.max_grad_norm);
    wf32(out, st.optimizer.max_grad_value);
    w32(out, static_cast<uint32_t>(st.optimizer_states.size()));
    for (const OptimizerParamState& s : st.optimizer_states) {
        if (s.name.size() > 0xFFFFFFFFULL) {
            if (error) *error = "checkpoint: optimizer state name too long";
            return false;
        }
        if (s.m.size() != 0 && s.m.size() != s.size) {
            if (error) *error = "checkpoint: optimizer m buffer size mismatch";
            return false;
        }
        if (s.v.size() != 0 && s.v.size() != s.size) {
            if (error) *error = "checkpoint: optimizer v buffer size mismatch";
            return false;
        }
        wstr(out, s.name);
        w64(out, s.size);
        w64(out, static_cast<uint64_t>(s.m.size()));
        for (float f : s.m) wf32(out, f);
        w64(out, static_cast<uint64_t>(s.v.size()));
        for (float f : s.v) wf32(out, f);
    }
    return true;
}

bool build_schedule_section(const CheckpointState& st, std::vector<uint8_t>& out,
                            std::string* error) {
    std::string cfg_err;
    if (!validate_lr_schedule(st.schedule, &cfg_err)) {
        if (error) *error = "checkpoint: " + cfg_err;
        return false;
    }
    out.clear();
    w32(out, 1);  // schedule payload version
    w32(out, static_cast<uint32_t>(st.schedule.type));
    wf32(out, st.schedule.base_lr);
    wf32(out, st.schedule.min_lr);
    w64(out, st.schedule.warmup_steps);
    w64(out, st.schedule.total_steps);
    w64(out, st.schedule.decay_steps);
    wf32(out, st.schedule.decay_rate);
    wf32(out, st.schedule.power);
    wf32(out, st.schedule.restart_period);
    wf32(out, st.schedule.restart_mult);
    wf32(out, st.schedule.cycle_min_lr);
    return true;
}

bool build_parameters_section(const CheckpointState& st, std::vector<uint8_t>& out,
                              std::string* error) {
    if (st.parameters.size() > 0xFFFFFFFFULL) {
        if (error) *error = "checkpoint: too many parameters";
        return false;
    }
    out.clear();
    w32(out, 1);  // parameters payload version
    w32(out, static_cast<uint32_t>(st.parameters.size()));
    for (const Parameter& p : st.parameters) {
        if (p.name.size() > 0xFFFFFFFFULL) {
            if (error) *error = "checkpoint: parameter name too long";
            return false;
        }
        wstr(out, p.name);
        w64(out, static_cast<uint64_t>(p.values.size()));
        for (float f : p.values) wf32(out, f);
    }
    return true;
}

bool encode_sections(const CheckpointState& st, std::vector<SectionPayload>& sections,
                     std::string* error) {
    sections.clear();
    sections.resize(4);
    sections[0].id = CheckpointBridge::kSectionMetadata;
    sections[1].id = CheckpointBridge::kSectionOptimizer;
    sections[2].id = CheckpointBridge::kSectionSchedule;
    sections[3].id = CheckpointBridge::kSectionParameters;
    if (!build_metadata_section(st, sections[0].payload, error)) return false;
    if (!build_optimizer_section(st, sections[1].payload, error)) return false;
    if (!build_schedule_section(st, sections[2].payload, error)) return false;
    if (!build_parameters_section(st, sections[3].payload, error)) return false;
    return true;
}

bool parse_metadata_section(const uint8_t* data, size_t size, CheckpointState& out,
                            std::string* error) {
    Reader r(data, size);
    if (r.u32() != 1) {
        if (error) *error = "checkpoint: unsupported metadata payload version";
        return false;
    }
    out.step = r.u64();
    out.epoch = r.u64();
    const uint32_t count = r.u32();
    for (uint32_t i = 0; i < count && r.ok; ++i) {
        std::string key = r.str();
        std::string val = r.str();
        if (!r.ok) break;
        out.metadata[key] = val;
    }
    if (!r.ok || !r.at_end()) {
        if (error) *error = "checkpoint: malformed metadata section";
        return false;
    }
    return true;
}

bool parse_optimizer_section(const uint8_t* data, size_t size, CheckpointState& out,
                             std::string* error) {
    Reader r(data, size);
    if (r.u32() != 1) {
        if (error) *error = "checkpoint: unsupported optimizer payload version";
        return false;
    }
    OptimizerConfig cfg;
    cfg.type = static_cast<OptimizerType>(r.u32());
    cfg.nesterov = (r.u8() != 0);
    cfg.decouple_weight_decay = (r.u8() != 0);
    if (r.u16() != 0) {
        if (error) *error = "checkpoint: nonzero optimizer reserved field";
        return false;
    }
    cfg.lr = r.f32();
    cfg.momentum = r.f32();
    cfg.weight_decay = r.f32();
    cfg.beta1 = r.f32();
    cfg.beta2 = r.f32();
    cfg.eps = r.f32();
    cfg.max_grad_norm = r.f32();
    cfg.max_grad_value = r.f32();
    std::string cfg_err;
    if (!validate_optimizer_config(cfg, &cfg_err)) {
        if (error) *error = "checkpoint: " + cfg_err;
        return false;
    }
    const uint32_t count = r.u32();
    std::vector<OptimizerParamState> states;
    states.reserve(std::min<uint64_t>(count, size / 16 + 1));
    for (uint32_t i = 0; i < count && r.ok; ++i) {
        OptimizerParamState s;
        s.name = r.str();
        s.size = r.u64();
        const uint64_t mcount = r.u64();
        if (!r.ok || (mcount != 0 && mcount != s.size)) {
            if (error) *error = "checkpoint: invalid optimizer m count";
            return false;
        }
        if (mcount > (std::numeric_limits<size_t>::max() / sizeof(float)) ||
            mcount * sizeof(float) > size - r.pos) {
            if (error) *error = "checkpoint: optimizer m buffer exceeds section";
            return false;
        }
        s.m.resize(static_cast<size_t>(mcount));
        for (uint64_t k = 0; k < mcount; ++k) {
            s.m[static_cast<size_t>(k)] = r.f32();
            if (!std::isfinite(static_cast<double>(s.m[static_cast<size_t>(k)]))) {
                if (error) *error = "checkpoint: non-finite optimizer moment";
                return false;
            }
        }
        const uint64_t vcount = r.u64();
        if (!r.ok || (vcount != 0 && vcount != s.size)) {
            if (error) *error = "checkpoint: invalid optimizer v count";
            return false;
        }
        if (vcount > (std::numeric_limits<size_t>::max() / sizeof(float)) ||
            vcount * sizeof(float) > size - r.pos) {
            if (error) *error = "checkpoint: optimizer v buffer exceeds section";
            return false;
        }
        s.v.resize(static_cast<size_t>(vcount));
        for (uint64_t k = 0; k < vcount; ++k) {
            s.v[static_cast<size_t>(k)] = r.f32();
            if (!r.ok || !std::isfinite(static_cast<double>(s.v[static_cast<size_t>(k)])) ||
                s.v[static_cast<size_t>(k)] < 0.0f) {
                if (error) *error = "checkpoint: invalid optimizer second moment";
                return false;
            }
        }
        states.push_back(std::move(s));
    }
    if (!r.ok || !r.at_end()) {
        if (error) *error = "checkpoint: malformed optimizer section";
        return false;
    }
    out.optimizer = cfg;
    out.optimizer_states = std::move(states);
    return true;
}

bool parse_schedule_section(const uint8_t* data, size_t size, CheckpointState& out,
                            std::string* error) {
    Reader r(data, size);
    if (r.u32() != 1) {
        if (error) *error = "checkpoint: unsupported schedule payload version";
        return false;
    }
    LRScheduleConfig cfg;
    cfg.type = static_cast<LRScheduleType>(r.u32());
    cfg.base_lr = r.f32();
    cfg.min_lr = r.f32();
    cfg.warmup_steps = r.u64();
    cfg.total_steps = r.u64();
    cfg.decay_steps = r.u64();
    cfg.decay_rate = r.f32();
    cfg.power = r.f32();
    cfg.restart_period = r.f32();
    cfg.restart_mult = r.f32();
    cfg.cycle_min_lr = r.f32();
    std::string cfg_err;
    if (!validate_lr_schedule(cfg, &cfg_err)) {
        if (error) *error = "checkpoint: " + cfg_err;
        return false;
    }
    if (!r.ok || !r.at_end()) {
        if (error) *error = "checkpoint: malformed schedule section";
        return false;
    }
    out.schedule = cfg;
    return true;
}

bool parse_parameters_section(const uint8_t* data, size_t size, CheckpointState& out,
                              std::string* error) {
    Reader r(data, size);
    if (r.u32() != 1) {
        if (error) *error = "checkpoint: unsupported parameters payload version";
        return false;
    }
    const uint32_t count = r.u32();
    std::vector<Parameter> params;
    params.reserve(std::min<uint64_t>(count, size / 12 + 1));
    for (uint32_t i = 0; i < count && r.ok; ++i) {
        Parameter p;
        p.name = r.str();
        const uint64_t n = r.u64();
        if (!r.ok ||
            n > (std::numeric_limits<size_t>::max() / sizeof(float)) ||
            n * sizeof(float) > size - r.pos) {
            if (error) *error = "checkpoint: parameter values exceed section";
            return false;
        }
        p.values.resize(static_cast<size_t>(n));
        for (uint64_t k = 0; k < n; ++k) {
            p.values[static_cast<size_t>(k)] = r.f32();
        }
        p.grad.clear();
        params.push_back(std::move(p));
    }
    if (!r.ok || !r.at_end()) {
        if (error) *error = "checkpoint: malformed parameters section";
        return false;
    }
    out.parameters = std::move(params);
    return true;
}

bool decode_sections(const std::vector<SectionPayload>& sections, CheckpointState& out,
                     std::string* error) {
    const SectionPayload* meta = nullptr;
    const SectionPayload* opt = nullptr;
    const SectionPayload* sched = nullptr;
    const SectionPayload* params = nullptr;
    for (const SectionPayload& s : sections) {
        if (s.id == CheckpointBridge::kSectionMetadata) {
            if (meta) {
                if (error) *error = "checkpoint: duplicate metadata section";
                return false;
            }
            meta = &s;
        } else if (s.id == CheckpointBridge::kSectionOptimizer) {
            if (opt) {
                if (error) *error = "checkpoint: duplicate optimizer section";
                return false;
            }
            opt = &s;
        } else if (s.id == CheckpointBridge::kSectionSchedule) {
            if (sched) {
                if (error) *error = "checkpoint: duplicate schedule section";
                return false;
            }
            sched = &s;
        } else if (s.id == CheckpointBridge::kSectionParameters) {
            if (params) {
                if (error) *error = "checkpoint: duplicate parameters section";
                return false;
            }
            params = &s;
        }
    }
    if (!meta || !opt || !sched || !params) {
        if (error) *error = "checkpoint: missing required checkpoint section";
        return false;
    }
    CheckpointState parsed;
    if (!parse_metadata_section(meta->payload.data(), meta->payload.size(), parsed, error)) {
        return false;
    }
    if (!parse_optimizer_section(opt->payload.data(), opt->payload.size(), parsed, error)) {
        return false;
    }
    if (!parse_schedule_section(sched->payload.data(), sched->payload.size(), parsed, error)) {
        return false;
    }
    if (!parse_parameters_section(params->payload.data(), params->payload.size(), parsed,
                                  error)) {
        return false;
    }
    out = std::move(parsed);
    if (error) error->clear();
    return true;
}

bool fail(std::string* error, const char* msg) {
    if (error) *error = msg;
    return false;
}

}  // namespace

bool CheckpointBridge::serialize(const CheckpointState& state, std::vector<uint8_t>& out,
                                 std::string* error) {
    std::vector<SectionPayload> sections;
    if (!encode_sections(state, sections, error)) {
        return false;
    }
    const uint32_t section_count = static_cast<uint32_t>(sections.size());
    const uint64_t directory_size = static_cast<uint64_t>(section_count) * kSectionEntrySize;
    const uint64_t first_section_offset = align64(kHeaderSize + directory_size);

    std::vector<uint64_t> offsets(section_count, 0);
    uint64_t cur = first_section_offset;
    uint64_t last_end = cur;
    for (uint32_t i = 0; i < section_count; ++i) {
        offsets[i] = cur;
        last_end = cur + static_cast<uint64_t>(sections[i].payload.size());
        cur = align64(last_end);
    }
    const uint64_t footer_offset = align64(last_end);
    const uint64_t file_size = footer_offset + kFooterSize;
    if (file_size > static_cast<uint64_t>(std::numeric_limits<size_t>::max())) {
        return fail(error, "checkpoint: serialized stream too large");
    }
    out.assign(static_cast<size_t>(file_size), 0);
    std::vector<uint8_t>& b = out;

    // Header.
    std::memcpy(b.data(), kMagic, 8);
    put_u16(b, 8, kVersionMajor);
    put_u16(b, 10, kVersionMinor);
    put_u32(b, 12, kHeaderSize);
    put_u32(b, 16, section_count);
    put_u32(b, 20, 0x0Fu);  // LE | ZERO_COPY_CLEAN | STRICT_CHECKSUMS | DETERMINISTIC_BUILD
    put_u32(b, 24, kChecksumAlg);
    put_u32(b, 28, 0);
    put_u64(b, 32, kHeaderSize);
    put_u64(b, 40, directory_size);
    put_u32(b, 48, 0);
    put_u32(b, 52, 0);
    put_u64(b, 56, file_size);
    put_u64(b, 64, footer_offset);
    put_u64(b, 72, 0);  // created_unix: fixed 0 for deterministic output
    put_u64(b, 80, 0);
    put_u64(b, 88, first_section_offset);

    // Directory + payloads.
    for (uint32_t i = 0; i < section_count; ++i) {
        const std::vector<uint8_t>& payload = sections[i].payload;
        const uint64_t off = offsets[i];
        const uint64_t sz = static_cast<uint64_t>(payload.size());
        const uint32_t c32c = crc32c(payload.data(), payload.size());
        const uint32_t c32 = crc32(payload.data(), payload.size());
        const uint64_t e = kHeaderSize + static_cast<uint64_t>(i) * kSectionEntrySize;
        put_u32(b, static_cast<size_t>(e + 0), sections[i].id);
        put_u16(b, static_cast<size_t>(e + 4), static_cast<uint16_t>(kKindMetadata));
        put_u16(b, static_cast<size_t>(e + 6),
                static_cast<uint16_t>(kSectionFlagRequired | kSectionFlagBlob));
        put_u64(b, static_cast<size_t>(e + 8), off);
        put_u64(b, static_cast<size_t>(e + 16), sz);
        put_u64(b, static_cast<size_t>(e + 24), 0);
        put_u32(b, static_cast<size_t>(e + 32), c32c);
        put_u32(b, static_cast<size_t>(e + 36), c32);
        put_u32(b, static_cast<size_t>(e + 40), kAlignment);
        put_u32(b, static_cast<size_t>(e + 44), kPayloadVersion);
        put_u64(b, static_cast<size_t>(e + 48), 0);
        put_u64(b, static_cast<size_t>(e + 56), 0);
        if (sz > 0) {
            std::memcpy(b.data() + off, payload.data(), payload.size());
        }
    }

    const uint32_t directory_crc =
        crc32c(b.data() + kHeaderSize, static_cast<size_t>(directory_size));
    put_u32(b, 48, directory_crc);

    // Header CRC over 0..127 with the CRC field zeroed.
    const uint32_t header_crc = crc32c(b.data(), kHeaderSize);
    put_u32(b, 28, header_crc);

    // Footer.
    std::memcpy(b.data() + footer_offset, "QWFTR2\0\0", 8);
    put_u32(b, static_cast<size_t>(footer_offset + 8), kFooterSize);
    put_u32(b, static_cast<size_t>(footer_offset + 12), kChecksumAlg);
    put_u64(b, static_cast<size_t>(footer_offset + 16), kHeaderSize);
    put_u64(b, static_cast<size_t>(footer_offset + 24), directory_size);
    put_u32(b, static_cast<size_t>(footer_offset + 32), directory_crc);
    put_u32(b, static_cast<size_t>(footer_offset + 36), 0);
    put_u64(b, static_cast<size_t>(footer_offset + 40), file_size);
    put_u32(b, static_cast<size_t>(footer_offset + 48), 0);
    put_u32(b, static_cast<size_t>(footer_offset + 52), 0);
    std::memcpy(b.data() + footer_offset + 56, "QEND2\0\0\0", 8);

    const uint32_t file_crc = crc32c(b.data(), static_cast<size_t>(footer_offset));
    put_u32(b, static_cast<size_t>(footer_offset + 48), file_crc);
    const uint32_t footer_crc = crc32c(b.data() + footer_offset, kFooterSize);
    put_u32(b, static_cast<size_t>(footer_offset + 36), footer_crc);

    if (error) error->clear();
    return true;
}

bool CheckpointBridge::deserialize(const std::vector<uint8_t>& bytes, CheckpointState& out,
                                   std::string* error) {
    if (bytes.size() < kHeaderSize + kFooterSize) {
        return fail(error, "checkpoint: stream too small");
    }
    if (std::memcmp(bytes.data(), kMagic, 8) != 0) {
        return fail(error, "checkpoint: bad header magic");
    }
    const uint16_t vmaj = get_u16(bytes, 8);
    const uint16_t vmin = get_u16(bytes, 10);
    if (vmaj != kVersionMajor) {
        return fail(error, "checkpoint: unsupported major version");
    }
    if (vmin > kVersionMinor) {
        return fail(error, "checkpoint: unsupported minor version");
    }
    if (get_u32(bytes, 12) != kHeaderSize) {
        return fail(error, "checkpoint: bad header_size");
    }
    const uint32_t section_count = get_u32(bytes, 16);
    if (section_count > 4096) {
        return fail(error, "checkpoint: too many sections");
    }
    const uint32_t flags = get_u32(bytes, 20);
    if ((flags & ~0x0Fu) != 0) {
        return fail(error, "checkpoint: unknown header flags");
    }
    if ((flags & 1u) == 0 || (flags & 2u) == 0) {
        return fail(error, "checkpoint: required header flags missing");
    }
    if (get_u32(bytes, 24) != kChecksumAlg) {
        return fail(error, "checkpoint: bad checksum algorithm");
    }
    const uint64_t directory_offset = get_u64(bytes, 32);
    const uint64_t directory_size = get_u64(bytes, 40);
    if (directory_offset != kHeaderSize ||
        directory_size != static_cast<uint64_t>(section_count) * kSectionEntrySize) {
        return fail(error, "checkpoint: bad directory placement");
    }
    if (get_u32(bytes, 52) != 0) {
        return fail(error, "checkpoint: nonzero header reserved field");
    }
    const uint64_t file_size = get_u64(bytes, 56);
    const uint64_t footer_offset = get_u64(bytes, 64);
    if (file_size != static_cast<uint64_t>(bytes.size())) {
        return fail(error, "checkpoint: file_size mismatch");
    }
    if (file_size < kHeaderSize + kFooterSize ||
        footer_offset != file_size - kFooterSize) {
        return fail(error, "checkpoint: bad footer placement");
    }
    const uint64_t first_section_offset = get_u64(bytes, 88);
    if (first_section_offset != align64(kHeaderSize + directory_size)) {
        return fail(error, "checkpoint: bad first_section_offset");
    }
    // created_unix is informational and accepted as-is. feature_bits bits 8..63
    // are reserved and must be zero.
    if ((get_u64(bytes, 80) & ~0xFFULL) != 0) {
        return fail(error, "checkpoint: reserved feature bits set");
    }
    for (size_t off : {size_t(96), size_t(104), size_t(112), size_t(120)}) {
        if (get_u64(bytes, off) != 0) {
            return fail(error, "checkpoint: nonzero header reserved area");
        }
    }
    // Header CRC.
    {
        std::vector<uint8_t> hdr(bytes.begin(), bytes.begin() + kHeaderSize);
        put_u32(hdr, 28, 0);
        if (crc32c(hdr.data(), hdr.size()) != get_u32(bytes, 28)) {
            return fail(error, "checkpoint: header checksum mismatch");
        }
        const uint32_t dir_crc =
            crc32c(bytes.data() + kHeaderSize, static_cast<size_t>(directory_size));
        if (dir_crc != get_u32(bytes, 48)) {
            return fail(error, "checkpoint: directory checksum mismatch");
        }
    }
    // Footer.
    const uint8_t* foot = bytes.data() + static_cast<size_t>(footer_offset);
    if (std::memcmp(foot, "QWFTR2\0\0", 8) != 0) {
        return fail(error, "checkpoint: bad footer magic");
    }
    if (get_u32(bytes, static_cast<size_t>(footer_offset + 8)) != kFooterSize ||
        get_u32(bytes, static_cast<size_t>(footer_offset + 12)) != kChecksumAlg) {
        return fail(error, "checkpoint: bad footer header");
    }
    if (get_u64(bytes, static_cast<size_t>(footer_offset + 16)) != directory_offset ||
        get_u64(bytes, static_cast<size_t>(footer_offset + 24)) != directory_size ||
        get_u32(bytes, static_cast<size_t>(footer_offset + 32)) != get_u32(bytes, 48)) {
        return fail(error, "checkpoint: footer directory copies mismatch");
    }
    if (get_u64(bytes, static_cast<size_t>(footer_offset + 40)) != file_size ||
        get_u32(bytes, static_cast<size_t>(footer_offset + 52)) != 0) {
        return fail(error, "checkpoint: bad footer fields");
    }
    if (std::memcmp(foot + 56, "QEND2\0\0\0", 8) != 0) {
        return fail(error, "checkpoint: bad end magic");
    }
    {
        std::vector<uint8_t> ftr(foot, foot + kFooterSize);
        put_u32(ftr, 36, 0);
        if (crc32c(ftr.data(), ftr.size()) !=
            get_u32(bytes, static_cast<size_t>(footer_offset + 36))) {
            return fail(error, "checkpoint: footer checksum mismatch");
        }
        const uint32_t file_crc = crc32c(bytes.data(), static_cast<size_t>(footer_offset));
        if (file_crc != get_u32(bytes, static_cast<size_t>(footer_offset + 48))) {
            return fail(error, "checkpoint: file checksum mismatch");
        }
    }

    // Directory entries.
    std::set<uint32_t> ids;
    std::vector<SectionPayload> known;
    uint64_t prev_end = first_section_offset;
    for (uint32_t i = 0; i < section_count; ++i) {
        const size_t e = kHeaderSize + static_cast<size_t>(i) * kSectionEntrySize;
        const uint32_t id = get_u32(bytes, e + 0);
        const uint16_t kind = get_u16(bytes, e + 4);
        const uint16_t eflags = get_u16(bytes, e + 6);
        const uint64_t offset = get_u64(bytes, e + 8);
        const uint64_t size = get_u64(bytes, e + 16);
        const uint32_t ec32c = get_u32(bytes, e + 32);
        const uint32_t ec32 = get_u32(bytes, e + 36);
        const uint32_t alignment = get_u32(bytes, e + 40);
        const uint32_t pver = get_u32(bytes, e + 44);
        if (!ids.insert(id).second) {
            return fail(error, "checkpoint: duplicate section id");
        }
        if (kind < 1 || kind > 8) {
            return fail(error, "checkpoint: unknown section kind");
        }
        if ((eflags & ~3u) != 0) {
            return fail(error, "checkpoint: invalid section flags");
        }
        if (alignment < 64 || (alignment & (alignment - 1)) != 0) {
            return fail(error, "checkpoint: invalid section alignment");
        }
        if (offset % alignment != 0 || offset < first_section_offset) {
            return fail(error, "checkpoint: misaligned or out-of-bounds section offset");
        }
        if (offset < prev_end) {
            return fail(error, "checkpoint: overlapping or unsorted sections");
        }
        if (size > footer_offset - offset) {
            return fail(error, "checkpoint: section payload exceeds file");
        }
        if (get_u64(bytes, e + 48) != 0 || get_u64(bytes, e + 56) != 0) {
            return fail(error, "checkpoint: nonzero section reserved field");
        }
        if (pver > kPayloadVersion) {
            return fail(error, "checkpoint: unsupported section payload version");
        }
        for (uint64_t gap = prev_end; gap < offset; ++gap) {
            if (bytes[static_cast<size_t>(gap)] != 0) {
                return fail(error, "checkpoint: nonzero padding between sections");
            }
        }
        prev_end = offset + size;
        const uint8_t* payload = bytes.data() + static_cast<size_t>(offset);
        if (crc32c(payload, static_cast<size_t>(size)) != ec32c ||
            crc32(payload, static_cast<size_t>(size)) != ec32) {
            return fail(error, "checkpoint: section checksum mismatch");
        }
        const bool known_id =
            id == kSectionMetadata || id == kSectionOptimizer ||
            id == kSectionSchedule || id == kSectionParameters;
        if (known_id) {
            if (pver != kPayloadVersion) {
                return fail(error, "checkpoint: bad checkpoint section payload version");
            }
            SectionPayload sp;
            sp.id = id;
            sp.payload.assign(payload, payload + size);
            known.push_back(std::move(sp));
        } else if ((eflags & kSectionFlagRequired) != 0) {
            return fail(error, "checkpoint: unknown required section");
        }
    }
    if (!decode_sections(known, out, error)) {
        return false;
    }
    if (error) error->clear();
    return true;
}

bool CheckpointBridge::serialize_section_payload(const CheckpointState& state,
                                                 std::vector<uint8_t>& out,
                                                 std::string* error) {
    std::vector<SectionPayload> sections;
    if (!encode_sections(state, sections, error)) {
        return false;
    }
    const uint32_t count = static_cast<uint32_t>(sections.size());
    const uint64_t prefix = 16 + static_cast<uint64_t>(count) * 24;
    std::vector<uint64_t> offsets(count, 0);
    uint64_t cur = prefix;
    for (uint32_t i = 0; i < count; ++i) {
        offsets[i] = cur;
        cur += static_cast<uint64_t>(sections[i].payload.size());
    }
    const uint64_t total = cur + 4;
    out.assign(static_cast<size_t>(total), 0);
    static const uint8_t magic[8] = {'Q', 'W', 'C', 'K', 'P', 'T', '1', 0};
    std::memcpy(out.data(), magic, 8);
    put_u16(out, 8, 1);
    put_u16(out, 10, 0);
    put_u32(out, 12, count);
    for (uint32_t i = 0; i < count; ++i) {
        const size_t e = 16 + static_cast<size_t>(i) * 24;
        const std::vector<uint8_t>& p = sections[i].payload;
        put_u32(out, e + 0, sections[i].id);
        put_u32(out, e + 4, 0);
        put_u64(out, e + 8, static_cast<uint64_t>(p.size()));
        put_u32(out, e + 16, crc32c(p.data(), p.size()));
        put_u32(out, e + 20, crc32(p.data(), p.size()));
        if (!p.empty()) {
            std::memcpy(out.data() + offsets[i], p.data(), p.size());
        }
    }
    const uint32_t tail = crc32c(out.data(), static_cast<size_t>(total - 4));
    put_u32(out, static_cast<size_t>(total - 4), tail);
    if (error) error->clear();
    return true;
}

bool CheckpointBridge::deserialize_section_payload(const std::vector<uint8_t>& bytes,
                                                   CheckpointState& out,
                                                   std::string* error) {
    static const uint8_t magic[8] = {'Q', 'W', 'C', 'K', 'P', 'T', '1', 0};
    if (bytes.size() < 20 || std::memcmp(bytes.data(), magic, 8) != 0) {
        return fail(error, "checkpoint payload: bad magic or size");
    }
    if (get_u16(bytes, 8) != 1 || get_u16(bytes, 10) != 0) {
        return fail(error, "checkpoint payload: unsupported version");
    }
    const uint32_t count = get_u32(bytes, 12);
    if (count == 0 || count > 64) {
        return fail(error, "checkpoint payload: invalid section count");
    }
    const uint64_t prefix = 16 + static_cast<uint64_t>(count) * 24;
    if (bytes.size() < prefix + 4) {
        return fail(error, "checkpoint payload: truncated header");
    }
    if (crc32c(bytes.data(), bytes.size() - 4) !=
        get_u32(bytes, bytes.size() - 4)) {
        return fail(error, "checkpoint payload: checksum mismatch");
    }
    uint64_t cur = prefix;
    std::vector<SectionPayload> sections;
    for (uint32_t i = 0; i < count; ++i) {
        const size_t e = 16 + static_cast<size_t>(i) * 24;
        const uint32_t id = get_u32(bytes, e + 0);
        if (get_u32(bytes, e + 4) != 0) {
            return fail(error, "checkpoint payload: nonzero reserved entry field");
        }
        const uint64_t size = get_u64(bytes, e + 8);
        const uint32_t c32c = get_u32(bytes, e + 16);
        const uint32_t c32 = get_u32(bytes, e + 20);
        if (size > bytes.size() - 4 - cur) {
            return fail(error, "checkpoint payload: section size out of bounds");
        }
        const uint8_t* p = bytes.data() + static_cast<size_t>(cur);
        if (crc32c(p, static_cast<size_t>(size)) != c32c ||
            crc32(p, static_cast<size_t>(size)) != c32) {
            return fail(error, "checkpoint payload: section checksum mismatch");
        }
        SectionPayload sp;
        sp.id = id;
        sp.payload.assign(p, p + size);
        sections.push_back(std::move(sp));
        cur += size;
    }
    if (cur + 4 != bytes.size()) {
        return fail(error, "checkpoint payload: trailing bytes");
    }
    if (!decode_sections(sections, out, error)) {
        return false;
    }
    if (error) error->clear();
    return true;
}

bool CheckpointBridge::save_file(const std::string& path, const CheckpointState& state,
                                 std::string* error) {
    if (path.empty()) {
        return fail(error, "checkpoint: empty path");
    }
    std::vector<uint8_t> bytes;
    if (!serialize(state, bytes, error)) {
        return false;
    }
    std::ofstream f(path, std::ios::binary | std::ios::trunc);
    if (!f) {
        return fail(error, "checkpoint: cannot open output file");
    }
    f.write(reinterpret_cast<const char*>(bytes.data()),
            static_cast<std::streamsize>(bytes.size()));
    if (!f.good()) {
        return fail(error, "checkpoint: write failed");
    }
    f.close();
    if (!f) {
        return fail(error, "checkpoint: close failed");
    }
    if (error) error->clear();
    return true;
}

bool CheckpointBridge::load_file(const std::string& path, CheckpointState& out,
                                 std::string* error) {
    if (path.empty()) {
        return fail(error, "checkpoint: empty path");
    }
    std::ifstream f(path, std::ios::binary | std::ios::ate);
    if (!f) {
        return fail(error, "checkpoint: cannot open input file");
    }
    const std::streamoff len = f.tellg();
    if (len < 0) {
        return fail(error, "checkpoint: cannot determine file size");
    }
    f.seekg(0, std::ios::beg);
    std::vector<uint8_t> bytes(static_cast<size_t>(len));
    if (len > 0) {
        f.read(reinterpret_cast<char*>(bytes.data()), static_cast<std::streamsize>(len));
        if (!f) {
            return fail(error, "checkpoint: read failed");
        }
    }
    return deserialize(bytes, out, error);
}

}  // namespace qwan::train
