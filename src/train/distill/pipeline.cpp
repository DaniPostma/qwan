#include "pipeline.hpp"

#include "../checksum.hpp"

#include <algorithm>
#include <cmath>
#include <cstring>
#include <fstream>
#include <limits>
#include <set>

namespace qwan::train::distill {

namespace {

void put_u16(std::vector<uint8_t>& b, uint16_t v) {
    b.push_back(static_cast<uint8_t>(v & 0xFFu));
    b.push_back(static_cast<uint8_t>((v >> 8) & 0xFFu));
}
void put_u32(std::vector<uint8_t>& b, uint32_t v) {
    for (int i = 0; i < 4; ++i) b.push_back(static_cast<uint8_t>((v >> (8 * i)) & 0xFFu));
}
void put_u64(std::vector<uint8_t>& b, uint64_t v) {
    for (int i = 0; i < 8; ++i) b.push_back(static_cast<uint8_t>((v >> (8 * i)) & 0xFFu));
}
void put_f32(std::vector<uint8_t>& b, float v) {
    uint32_t bits = 0;
    std::memcpy(&bits, &v, sizeof(bits));
    put_u32(b, bits);
}
void put_f64(std::vector<uint8_t>& b, double v) {
    uint64_t bits = 0;
    std::memcpy(&bits, &v, sizeof(bits));
    put_u64(b, bits);
}
void put_bytes(std::vector<uint8_t>& b, const void* p, std::size_t n) {
    const uint8_t* c = static_cast<const uint8_t*>(p);
    b.insert(b.end(), c, c + n);
}
void put_string(std::vector<uint8_t>& b, const std::string& s) {
    put_u32(b, static_cast<uint32_t>(s.size()));
    put_bytes(b, s.data(), s.size());
}
void put_u32_at(std::vector<uint8_t>& b, std::size_t off, uint32_t v) {
    for (int i = 0; i < 4; ++i) {
        b[off + static_cast<std::size_t>(i)] = static_cast<uint8_t>((v >> (8 * i)) & 0xFFu);
    }
}
void put_u64_at(std::vector<uint8_t>& b, std::size_t off, uint64_t v) {
    for (int i = 0; i < 8; ++i) {
        b[off + static_cast<std::size_t>(i)] = static_cast<uint8_t>((v >> (8 * i)) & 0xFFu);
    }
}

uint32_t get_u32(const uint8_t* p) {
    uint32_t v = 0;
    for (int i = 0; i < 4; ++i) v |= static_cast<uint32_t>(p[i]) << (8 * i);
    return v;
}
uint64_t get_u64(const uint8_t* p) {
    uint64_t v = 0;
    for (int i = 0; i < 8; ++i) v |= static_cast<uint64_t>(p[i]) << (8 * i);
    return v;
}
float bits_float(uint32_t bits) {
    float f = 0.0f;
    std::memcpy(&f, &bits, sizeof(f));
    return f;
}
double bits_double(uint64_t bits) {
    double d = 0.0;
    std::memcpy(&d, &bits, sizeof(d));
    return d;
}

struct Cursor {
    const uint8_t* p = nullptr;
    std::size_t size = 0;
    std::size_t pos = 0;
    std::size_t left() const { return pos <= size ? size - pos : 0; }
    bool need(std::size_t n) const { return pos <= size && n <= size - pos; }
};

bool read_u32(Cursor& c, uint32_t& v) {
    if (!c.need(4)) return false;
    v = get_u32(c.p + c.pos);
    c.pos += 4;
    return true;
}
bool read_u64(Cursor& c, uint64_t& v) {
    if (!c.need(8)) return false;
    v = get_u64(c.p + c.pos);
    c.pos += 8;
    return true;
}
bool read_f32(Cursor& c, float& v) {
    uint32_t bits = 0;
    if (!read_u32(c, bits)) return false;
    v = bits_float(bits);
    return true;
}
bool read_f64(Cursor& c, double& v) {
    uint64_t bits = 0;
    if (!read_u64(c, bits)) return false;
    v = bits_double(bits);
    return true;
}
bool read_string(Cursor& c, std::string& s) {
    uint32_t len = 0;
    if (!read_u32(c, len)) return false;
    if (len > c.left() || len > 16u * 1024u * 1024u) return false;
    s.assign(reinterpret_cast<const char*>(c.p + c.pos), len);
    c.pos += len;
    return true;
}

bool valid_quant_bits(uint32_t bits) { return bits == 32 || bits == 8 || bits == 4; }

uint64_t align64(uint64_t v) { return (v + 63ULL) & ~63ULL; }

}  // namespace

bool DistillArtifact::validate(std::string* error) const {
    auto fail = [&](const char* msg) {
        if (error) *error = msg;
        return false;
    };
    if (!validate_distillation_config(config, error)) return false;
    if (!valid_quant_bits(quant_bits)) return fail("artifact: quant_bits must be 32, 8 or 4");
    if (parameters.empty()) return fail("artifact: no student parameters");
    std::set<std::string> names;
    for (const auto& p : parameters) {
        if (p.name.empty()) return fail("artifact: parameter with empty name");
        if (!names.insert(p.name).second) return fail("artifact: duplicate parameter name");
        if (p.values.empty()) return fail("artifact: empty parameter");
        for (float v : p.values) {
            if (!std::isfinite(v)) return fail("artifact: non-finite parameter value");
        }
    }
    if (!std::isfinite(summary.mean_total_loss) ||
        !std::isfinite(summary.mean_kd_loss)) {
        return fail("artifact: non-finite summary loss");
    }
    return true;
}

bool serialize_distill_artifact(const DistillArtifact& artifact,
                                std::vector<uint8_t>& out, std::string* error) {
    if (!artifact.validate(error)) return false;
    std::vector<uint8_t> payload;
    // Config block.
    put_f32(payload, artifact.config.temperature);
    put_f32(payload, artifact.config.kd_weight);
    put_f32(payload, artifact.config.hard_weight);
    put_f32(payload, artifact.config.attention_weight);
    put_f32(payload, artifact.config.feature_weight);
    put_u32(payload, artifact.config.sparse_top_k);
    put_f32(payload, artifact.config.sparse_prob_threshold);
    put_f32(payload, artifact.config.sparse_keep_ratio);
    put_f32(payload, artifact.config.moe_aux_weight);
    put_u32(payload, artifact.config.hint_warmup_steps);
    put_u32(payload, artifact.config.hint_decay_start);
    put_u32(payload, artifact.config.hint_decay_steps);
    uint32_t flags = 0;
    if (artifact.config.use_cosine_feature) flags |= 1u;
    if (artifact.config.accumulate_grads) flags |= 2u;
    if (artifact.config.normalize_by_tokens) flags |= 4u;
    put_u32(payload, flags);
    put_u64(payload, artifact.config.seed);
    // Budget snapshot.
    put_u64(payload, artifact.budget.tokens);
    put_u64(payload, artifact.budget.samples);
    put_u64(payload, artifact.budget.steps);
    put_u64(payload, artifact.budget.flops);
    put_u64(payload, artifact.budget.trace_bytes);
    put_u64(payload, artifact.budget.remaining_tokens);
    put_u64(payload, artifact.budget.remaining_samples);
    put_u64(payload, artifact.budget.remaining_steps);
    put_u64(payload, artifact.budget.remaining_flops);
    put_u64(payload, artifact.budget.remaining_trace_bytes);
    put_u32(payload, artifact.budget.exhausted ? 1u : 0u);
    // Summary.
    put_u64(payload, artifact.summary.steps);
    put_u64(payload, artifact.summary.samples);
    put_u64(payload, artifact.summary.tokens);
    put_u64(payload, artifact.summary.flops);
    put_u64(payload, artifact.summary.trace_bytes);
    put_f64(payload, artifact.summary.mean_kd_loss);
    put_f64(payload, artifact.summary.mean_hard_loss);
    put_f64(payload, artifact.summary.mean_feature_loss);
    put_f64(payload, artifact.summary.mean_attention_loss);
    put_f64(payload, artifact.summary.mean_moe_aux_loss);
    put_f64(payload, artifact.summary.mean_total_loss);
    put_u32(payload, static_cast<uint32_t>(artifact.summary.loss_history.size()));
    for (double d : artifact.summary.loss_history) put_f64(payload, d);
    put_string(payload, artifact.teacher_fingerprint);
    // Metadata sorted by map order.
    put_u32(payload, static_cast<uint32_t>(artifact.metadata.size()));
    for (const auto& kv : artifact.metadata) {
        put_string(payload, kv.first);
        put_string(payload, kv.second);
    }
    // Parameters sorted by name for deterministic output-independent-of-order.
    std::vector<const Parameter*> params;
    params.reserve(artifact.parameters.size());
    for (const auto& p : artifact.parameters) params.push_back(&p);
    std::sort(params.begin(), params.end(),
              [](const Parameter* a, const Parameter* b) { return a->name < b->name; });
    for (const Parameter* p : params) {
        put_string(payload, p->name);
        put_u64(payload, static_cast<uint64_t>(p->values.size()));
        for (float v : p->values) put_f32(payload, v);
    }
    out.clear();
    out.reserve(64 + payload.size());
    static const uint8_t kMagic[8] = {'Q', 'D', 'I', 'S', 1, 0, 0, 0};
    out.insert(out.end(), kMagic, kMagic + 8);
    put_u16(out, 1);
    put_u16(out, 0);
    put_u32(out, 64);
    put_u32(out, 0);
    put_u32(out, artifact.quant_bits);
    put_u64(out, static_cast<uint64_t>(params.size()));
    put_u32(out, static_cast<uint32_t>(artifact.metadata.size()));
    put_u32(out, 0);
    put_u64(out, payload.size());
    put_u32(out, crc32c(payload.data(), payload.size()));
    put_u32(out, static_cast<uint32_t>(artifact.summary.loss_history.size()));
    put_u64(out, 0);
    out.insert(out.end(), payload.begin(), payload.end());
    return true;
}

bool deserialize_distill_artifact(const std::vector<uint8_t>& bytes,
                                  DistillArtifact& out, std::string* error) {
    auto fail = [&](const char* msg) {
        if (error) *error = msg;
        return false;
    };
    if (bytes.size() < 64) return fail("artifact: truncated header");
    static const uint8_t kMagic[4] = {'Q', 'D', 'I', 'S'};
    if (std::memcmp(bytes.data(), kMagic, 4) != 0) return fail("artifact: bad magic");
    uint16_t major = static_cast<uint16_t>(bytes[8] | (bytes[9] << 8));
    uint16_t minor = static_cast<uint16_t>(bytes[10] | (bytes[11] << 8));
    uint32_t header_size = get_u32(bytes.data() + 12);
    uint32_t reserved = get_u32(bytes.data() + 16);
    uint32_t quant_bits = get_u32(bytes.data() + 20);
    uint64_t param_count = get_u64(bytes.data() + 24);
    uint32_t metadata_count = get_u32(bytes.data() + 32);
    uint32_t reserved2 = get_u32(bytes.data() + 36);
    uint64_t payload_size = get_u64(bytes.data() + 40);
    uint32_t payload_crc = get_u32(bytes.data() + 48);
    uint32_t history_count = get_u32(bytes.data() + 52);
    uint64_t reserved3 = get_u64(bytes.data() + 56);
    if (major != 1 || minor != 0 || header_size != 64 || reserved != 0 ||
        reserved2 != 0 || reserved3 != 0) {
        return fail("artifact: unsupported header");
    }
    if (!valid_quant_bits(quant_bits)) return fail("artifact: invalid quant_bits");
    if (payload_size != bytes.size() - 64) return fail("artifact: payload size mismatch");
    if (crc32c(bytes.data() + 64, static_cast<std::size_t>(payload_size)) != payload_crc) {
        return fail("artifact: payload CRC mismatch");
    }
    if (param_count > 1000000ULL || metadata_count > 65536u || history_count > 10000000u) {
        return fail("artifact: unreasonable counts");
    }
    Cursor c{bytes.data() + 64, static_cast<std::size_t>(payload_size), 0};
    DistillArtifact a;
    a.quant_bits = quant_bits;
    auto rf = [&](float& v) { return read_f32(c, v); };
    auto rd = [&](double& v) { return read_f64(c, v); };
    if (!rf(a.config.temperature) || !rf(a.config.kd_weight) ||
        !rf(a.config.hard_weight) || !rf(a.config.attention_weight) ||
        !rf(a.config.feature_weight) || !read_u32(c, a.config.sparse_top_k) ||
        !rf(a.config.sparse_prob_threshold) || !rf(a.config.sparse_keep_ratio) ||
        !rf(a.config.moe_aux_weight) || !read_u32(c, a.config.hint_warmup_steps) ||
        !read_u32(c, a.config.hint_decay_start) || !read_u32(c, a.config.hint_decay_steps)) {
        return fail("artifact: truncated config");
    }
    uint32_t flags = 0;
    if (!read_u32(c, flags) || (flags & ~7u) != 0) return fail("artifact: bad config flags");
    a.config.use_cosine_feature = (flags & 1u) != 0;
    a.config.accumulate_grads = (flags & 2u) != 0;
    a.config.normalize_by_tokens = (flags & 4u) != 0;
    if (!read_u64(c, a.config.seed)) return fail("artifact: truncated seed");
    uint64_t* budget_fields[] = {&a.budget.tokens, &a.budget.samples, &a.budget.steps,
                                 &a.budget.flops, &a.budget.trace_bytes,
                                 &a.budget.remaining_tokens, &a.budget.remaining_samples,
                                 &a.budget.remaining_steps, &a.budget.remaining_flops,
                                 &a.budget.remaining_trace_bytes};
    for (uint64_t* field : budget_fields) {
        if (!read_u64(c, *field)) return fail("artifact: truncated budget");
    }
    uint32_t exhausted = 0;
    if (!read_u32(c, exhausted) || exhausted > 1) return fail("artifact: bad budget flag");
    a.budget.exhausted = exhausted != 0;
    if (!read_u64(c, a.summary.steps) || !read_u64(c, a.summary.samples) ||
        !read_u64(c, a.summary.tokens) || !read_u64(c, a.summary.flops) ||
        !read_u64(c, a.summary.trace_bytes) || !rd(a.summary.mean_kd_loss) ||
        !rd(a.summary.mean_hard_loss) || !rd(a.summary.mean_feature_loss) ||
        !rd(a.summary.mean_attention_loss) || !rd(a.summary.mean_moe_aux_loss) ||
        !rd(a.summary.mean_total_loss)) {
        return fail("artifact: truncated summary");
    }
    uint32_t hist = 0;
    if (!read_u32(c, hist) || hist != history_count) return fail("artifact: history count mismatch");
    a.summary.loss_history.resize(hist);
    for (uint32_t i = 0; i < hist; ++i) {
        if (!rd(a.summary.loss_history[i])) return fail("artifact: truncated history");
    }
    if (!read_string(c, a.teacher_fingerprint)) return fail("artifact: truncated fingerprint");
    uint32_t meta_n = 0;
    if (!read_u32(c, meta_n) || meta_n != metadata_count) return fail("artifact: metadata count mismatch");
    for (uint32_t i = 0; i < meta_n; ++i) {
        std::string k, v;
        if (!read_string(c, k) || !read_string(c, v)) return fail("artifact: truncated metadata");
        a.metadata[std::move(k)] = std::move(v);
    }
    if (param_count > c.left() / 12) return fail("artifact: truncated parameters");
    a.parameters.reserve(static_cast<std::size_t>(param_count));
    for (uint64_t pi = 0; pi < param_count; ++pi) {
        std::string name;
        uint64_t count = 0;
        if (!read_string(c, name) || !read_u64(c, count)) return fail("artifact: truncated parameter header");
        if (count == 0 || count > (c.left() / 4)) return fail("artifact: bad parameter size");
        Parameter p;
        p.name = std::move(name);
        p.values.resize(static_cast<std::size_t>(count));
        for (uint64_t i = 0; i < count; ++i) {
            if (!read_f32(c, p.values[static_cast<std::size_t>(i)])) {
                return fail("artifact: truncated parameter values");
            }
        }
        p.grad.assign(p.values.size(), 0.0f);
        a.parameters.push_back(std::move(p));
    }
    if (c.pos != c.size) return fail("artifact: trailing bytes");
    if (!a.validate(error)) return false;
    out = std::move(a);
    return true;
}

bool emit_distill_qbin_v2(const DistillArtifact& artifact,
                          std::vector<uint8_t>& out, std::string* error) {
    std::vector<uint8_t> payload;
    if (!serialize_distill_artifact(artifact, payload, error)) return false;
    const uint64_t dir_size = 64;  // one section
    const uint64_t first_off = align64(128 + dir_size);
    const uint64_t payload_off = first_off;
    const uint64_t footer_off = align64(payload_off + payload.size());
    const uint64_t file_size = footer_off + 64;
    out.assign(static_cast<std::size_t>(file_size), 0);

    // Header.
    static const uint8_t kHeaderMagic[8] = {'Q', 'W', 'B', 'I', 'N', '2', 0, 0};
    std::memcpy(out.data(), kHeaderMagic, 8);
    out[8] = 2; out[9] = 0;               // version 2.0
    out[10] = 0; out[11] = 0;
    put_u32_at(out, 12, 128);             // header_size
    put_u32_at(out, 16, 1);               // section_count
    // flags: LE | ZERO_COPY_CLEAN | STRICT_CHECKSUMS | DETERMINISTIC_BUILD
    put_u32_at(out, 20, 0x0Fu);
    put_u32_at(out, 24, 1);               // checksum_alg
    put_u32_at(out, 32, 128);             // directory_offset
    put_u64_at(out, 40, dir_size);        // directory_size
    put_u64_at(out, 56, file_size);
    put_u64_at(out, 64, footer_off);
    put_u64_at(out, 72, 0);               // created_unix
    put_u64_at(out, 80, 0);               // feature_bits
    put_u64_at(out, 88, first_off);

    // Directory entry for extension section 256 (kind 1 Metadata, BLOB).
    const std::size_t dir = 128;
    put_u32_at(out, dir + 0, kDistillQbinSectionId);
    out[dir + 4] = 1; out[dir + 5] = 0;   // kind 1
    out[dir + 6] = 2; out[dir + 7] = 0;   // flags BLOB
    put_u64_at(out, dir + 8, payload_off);
    put_u64_at(out, dir + 16, payload.size());
    put_u64_at(out, dir + 24, 0);         // count
    put_u32_at(out, dir + 32, crc32c(payload.data(), payload.size()));
    put_u32_at(out, dir + 36, crc32(payload.data(), payload.size()));
    put_u32_at(out, dir + 40, 64);        // alignment
    put_u32_at(out, dir + 44, 1);         // payload_version
    uint32_t dir_crc = crc32c(out.data() + dir, static_cast<std::size_t>(dir_size));
    put_u32_at(out, 48, dir_crc);
    // Header CRC with bytes 28..31 zeroed (already zero).
    put_u32_at(out, 28, crc32c(out.data(), 128));

    // Payload.
    std::memcpy(out.data() + payload_off, payload.data(), payload.size());

    // Footer.
    std::size_t f = static_cast<std::size_t>(footer_off);
    static const uint8_t kFooterMagic[8] = {'Q', 'W', 'F', 'T', 'R', '2', 0, 0};
    std::memcpy(out.data() + f, kFooterMagic, 8);
    put_u32_at(out, f + 8, 64);
    put_u32_at(out, f + 12, 1);
    put_u64_at(out, f + 16, 128);
    put_u64_at(out, f + 24, dir_size);
    put_u32_at(out, f + 32, dir_crc);
    put_u64_at(out, f + 40, file_size);
    put_u32_at(out, f + 48, crc32c(out.data(), f));
    static const uint8_t kEndMagic[8] = {'Q', 'E', 'N', 'D', '2', 0, 0, 0};
    std::memcpy(out.data() + f + 56, kEndMagic, 8);
    put_u32_at(out, f + 36, crc32c(out.data() + f, 64));
    return true;
}

bool read_distill_qbin_v2(const std::vector<uint8_t>& qbin,
                          DistillArtifact& out, std::string* error) {
    auto fail = [&](const char* msg) {
        if (error) *error = msg;
        return false;
    };
    static const uint8_t kMagic[8] = {'Q', 'W', 'B', 'I', 'N', '2', 0, 0};
    if (qbin.size() < 192 || std::memcmp(qbin.data(), kMagic, 8) != 0) {
        return fail("qbin: too small or bad magic");
    }
    if (get_u32(qbin.data() + 12) != 128) return fail("qbin: bad header size");
    uint32_t section_count = get_u32(qbin.data() + 16);
    if (section_count == 0 || section_count > 4096) return fail("qbin: bad section count");
    uint64_t dir_size = get_u64(qbin.data() + 40);
    if (dir_size != static_cast<uint64_t>(section_count) * 64) {
        return fail("qbin: directory size mismatch");
    }
    if (get_u32(qbin.data() + 48) !=
        crc32c(qbin.data() + 128, static_cast<std::size_t>(dir_size))) {
        return fail("qbin: directory CRC mismatch");
    }
    const uint8_t* target = nullptr;
    std::size_t target_size = 0;
    for (uint32_t i = 0; i < section_count; ++i) {
        const uint8_t* e = qbin.data() + 128 + i * 64;
        uint32_t id = get_u32(e);
        uint32_t kind = static_cast<uint32_t>(e[4] | (e[5] << 8));
        uint64_t off = get_u64(e + 8);
        uint64_t size = get_u64(e + 16);
        uint32_t crc_c = get_u32(e + 32);
        uint32_t crc_i = get_u32(e + 36);
        if (off > qbin.size() || size > qbin.size() - off) return fail("qbin: section out of range");
        if (crc32c(qbin.data() + off, static_cast<std::size_t>(size)) != crc_c) {
            return fail("qbin: section CRC32C mismatch");
        }
        if (id == kDistillQbinSectionId) {
            if (kind != 1) return fail("qbin: section 256 kind mismatch");
            target = qbin.data() + off;
            target_size = static_cast<std::size_t>(size);
        }
        (void)crc_i;
    }
    if (!target) return fail("qbin: section 256 not found");
    std::vector<uint8_t> payload(target, target + target_size);
    return deserialize_distill_artifact(payload, out, error);
}

bool CallbackQbinDistillHook::emit(const DistillArtifact& artifact,
                                   std::vector<uint8_t>& out,
                                   std::string* error) {
    if (!cb_) {
        if (error) *error = "CallbackQbinDistillHook: empty callback";
        return false;
    }
    if (!artifact.validate(error)) return false;
    return cb_(artifact, out, error);
}

bool DistillToQbinPipeline::emit(const DistillArtifact& artifact,
                                 std::vector<uint8_t>& out,
                                 std::string* error) const {
    if (!artifact.validate(error)) return false;
    if (hook_) return hook_->emit(artifact, out, error);
    if (callback_) {
        return callback_(artifact, out, error);
    }
    return emit_distill_qbin_v2(artifact, out, error);
}

bool DistillToQbinPipeline::emit_to_file(const DistillArtifact& artifact,
                                         const std::string& path,
                                         std::string* error) const {
    std::vector<uint8_t> bytes;
    if (!emit(artifact, bytes, error)) return false;
    std::ofstream f(path, std::ios::binary | std::ios::trunc);
    if (!f) {
        if (error) *error = "DistillToQbinPipeline: cannot open output file";
        return false;
    }
    f.write(reinterpret_cast<const char*>(bytes.data()),
            static_cast<std::streamsize>(bytes.size()));
    if (!f) {
        if (error) *error = "DistillToQbinPipeline: write failed";
        return false;
    }
    return true;
}

}  // namespace qwan::train::distill
